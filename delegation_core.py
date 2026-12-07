"""Hermes-independent delegation orchestration; execution services are injected.

anti fork of gogogoogle (MIT, Josef Acero). Changes: per-call model chain with fallback, `image` and `lookup`
roles, new-image detection, per-run usage in the result.
"""
import os
import re
import time
from pathlib import Path

EDIT_ROLES = ("do", "image")  # roles allowed to change the working tree
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")
FALLBACK_KINDS = ("quota", "model", "busy")  # failures that mean the model never did the work


def _images(workdir):
    """{relative path: (mtime, size)} for image files in workdir and one level below (bounded)."""
    out, root = {}, Path(workdir)
    try:
        for pattern in ("*", "*/*"):
            for p in root.glob(pattern):
                if p.is_file() and p.suffix.lower() in IMAGE_EXT and ".playwright-mcp" not in p.parts:
                    st = p.stat()
                    out[str(p.relative_to(root))] = (st.st_mtime, st.st_size)
                if len(out) > 5000:
                    return out
    except OSError:
        pass
    return out


def work(task, workdir, role, minutes, verify, resume, progress, api):
    _snap, _git, _agy, _log, _item_check, _verify, _role_prompt = (api[k] for k in ("_snap", "_git", "_agy", "_log", "_item_check", "_verify", "_role_prompt"))
    REPLY_LIMIT, DIFF_LIMIT = api["REPLY_LIMIT"], api["DIFF_LIMIT"]
    chain = list(api.get("WORKER_CHAIN") or [api["WORKER"]])
    web = role == "research" and api.get("WEB_RESEARCH") is True  # web research runs agy unprompted so it can fetch pages
    t0 = time.time()
    elapsed_start = time.monotonic()
    if progress:
        progress("WORKER")
    # A resumed conversation already has its brief; the new text is just the follow-up.
    prompt = task if resume else f"{_role_prompt(role)}\n\nTASK:\n{task}"
    before = _snap(workdir)
    initial_status = _git(workdir, "status", "--porcelain")
    images_before = _images(workdir) if role == "image" else None
    cooling = api["_cooling"]() if "_cooling" in api else {}
    live = [m for m in chain if m not in cooling] or chain[:1]
    tried, usage_rows = [], []
    for model in live:
        mt = time.time()
        status, text, kind, conv, usage = _agy(prompt, workdir, model, minutes, resume, allow_edits=(role in EDIT_ROLES or web))
        tried.append(model)
        usage_rows.append({"model": model, "status": status, "seconds": round(time.time() - mt),
                           "tokens_in": usage.get("input_tokens", 0), "tokens_out": usage.get("output_tokens", 0)})
        # Only move on when the model never really ran; a resumed conversation belongs to its model.
        if status == "OK" or resume or kind not in FALLBACK_KINDS:
            break
    WORKER = tried[-1]
    after = _snap(workdir)
    changed = before is not None and after is not None and after != before
    _log(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), role=role, model=WORKER, status=status, secs=round(time.time() - t0),
         resumed=bool(resume), tin=usage.get("input_tokens", 0), tout=usage.get("output_tokens", 0),
         tried=tried, **({"fail": kind} if status == "FAILED" else {}))
    out = {"status": status, "model": WORKER, "seconds": round(time.time() - t0), "conversation": conv, "result": text,
           "usage": usage_rows}
    if len(tried) > 1:
        out["fallback"] = "Worker fallback used; tried: " + ", ".join(tried)
    if role == "image":
        now = _images(workdir)
        new = sorted(p for p, v in now.items() if images_before.get(p) != v)
        out["images"] = [os.path.join(os.path.abspath(workdir), p) for p in new]
        if status == "OK" and not new:
            # agy's run "succeeds" even when its image subagent hits a quota wall; an image run without an image failed.
            quota_rx = dict(api.get("FAIL_KINDS") or []).get("quota")
            if quota_rx is not None and quota_rx.search(text or ""):
                out["status"], out["fail"] = "FAILED", "image_quota"
                reset = re.search(r"reset after\s+([0-9hms]+)", text or "")
                out["warning_images"] = ("Antigravity image quota is exhausted; no image was made"
                                         + (f" (resets in {reset.group(1)})." if reset else "."))
            else:
                out["status"] = "FAILED"
                out["warning_images"] = "No new image file appeared in workdir; agy may have kept it in its brain folder only."
    if role == "research" and not resume:
        coverage = _item_check(task, text)
        if coverage:
            out["item_check"] = coverage
    diff = ""
    if before is None or after is None:
        out["git"] = "Git change detection unavailable; changes could not be checked."
    else:
        out["git"] = {"changed": changed, "status": (_git(workdir, "status", "--porcelain") or "")[:1500],
                      "scope": "Ignored files and content changes within existing untracked or binary files may be missed."}
        diff = _git(workdir, "diff", "HEAD", "--stat", "-p")
        if changed and role not in EDIT_ROLES:  # read-only roles are enforced by checking, not trusting
            out["warning"] = (f"READ-ONLY VIOLATION: role '{role}' must not edit files but the working tree changed. "
                              "Inspect the changes and decide how to restore only unwanted work.")
    if (Path(workdir) / ".playwright-mcp").exists():
        out["browser_files"] = ("A .playwright-mcp/ folder exists here; it may predate this run. The change check ignores it. "
                                "Delete it or add it to .gitignore before `git add -A`.")
    if status == "TIMED OUT" and conv:
        out["note"] = f"Stopped at the {minutes}-minute limit; call again with resume='{conv}' to continue."
    if status == "OK" and verify:
        if progress:
            progress("VERIFYING")
        incomplete = (resume or len(text) > REPLY_LIMIT or diff is None or len(diff) > DIFF_LIMIT or before is None
                      or after is None or initial_status is None or "[anti] agy permission rules blocked:" in text
                      or "[Google sign-in URL redacted;" in text)
        out["verify"] = _verify(task, text, workdir, diff or "", web)
        verified_snapshot = _snap(workdir)
        if verified_snapshot is None or verified_snapshot != after:
            incomplete = True
            out["verifier_warning"] = "The working tree changed during verification or could not be checked."
        if incomplete:
            out["verify"] = out["verify"].replace("VERIFY PASS", "VERIFY INCOMPLETE", 1) + "\nResumed task, blocked action, truncated input, changed snapshot, or unavailable Git evidence requires manual review."
        else:
            untracked = _git(workdir, "ls-files", "-o", "--exclude-standard")
            if untracked is None:
                out["verify"] = out["verify"].replace("VERIFY PASS", "VERIFY INCOMPLETE", 1) + "\nUntracked file check failed."
            elif untracked:
                out["verify"] = out["verify"].replace("VERIFY PASS", "VERIFY LIMITED", 1) + "\nUntracked file contents are not in the git diff; inspect them separately."
            if re.search(r"(?m)^(Binary files .* differ|GIT binary patch)", diff or ""):
                out["verify"] = out["verify"].replace("VERIFY PASS", "VERIFY LIMITED", 1) + "\nBinary contents are not included in the diff."
            if initial_status:
                out["verify"] = out["verify"].replace("VERIFY PASS", "VERIFY LIMITED", 1) + "\nThe worktree already had changes; the diff may include prior work."
        if "warning" in out:  # a read-only role that edited files never passes
            out["verify"] = re.sub(r"^VERIFY [A-Z]+", "VERIFY FAIL", out["verify"], count=1) + "\nRead-only role changed the working tree."
    out["total_seconds"] = round(time.monotonic() - elapsed_start)
    if not verify:
        out["verify"] = "VERIFY SKIPPED: verification was disabled; result is unverified."
    return out
