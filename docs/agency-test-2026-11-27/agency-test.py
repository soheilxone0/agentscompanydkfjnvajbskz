"""Full advertising-agency brief: Laylat al-Qadr publisher campaign.

Checks every capability the brief names, and says plainly which ones exist.
Nothing here is asserted from documentation; each line is read back from the
running server or from bytes on disk.
"""
import json, re, time, urllib.error, urllib.request

PNG_SIG = bytes([0x89]) + b"PNG\r\n\x1a\n"

B, T = "http://localhost:8102", "agency-token-1111222233"
BRIEF = ("Design a complete advertising campaign for the publisher 'Laylat al-Qadr': "
         "market research, advertising strategy, social media posts, copy, "
         "a banner image, a short video, and an exhibition stand concept.")


def call(path, body=None, method=None, timeout=600):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(B + path, data=data, method=method or ("POST" if data else "GET"),
                                 headers={"X-Founder-Token": T, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "{}"
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"detail": raw[:300]}
    except Exception as e:
        return 0, {"detail": f"{type(e).__name__}: {e}"}


def head(label):
    print(f"\n{'=' * 74}\n{label}\n{'=' * 74}")


head("0) what is wired up")
s, c = call("/api/config")
print(f"   model      : {c.get('provider')} / {c.get('model')}  simulated={c.get('simulated')}")
s, m = call("/api/media")
print(f"   media      : enabled={m.get('enabled')} url={m.get('base_url')}")
s, probe = call("/api/media/probe")
print(f"   comfy probe: {s} {json.dumps(probe)[:110]}")
s, na = call("/api/native-apps")
apps = na.get("apps") if isinstance(na, dict) else na
if isinstance(apps, list):
    print(f"   native apps: {[(a.get('app_id') or a.get('name'), a.get('available')) for a in apps][:5]}")
else:
    print(f"   native apps: {s} {json.dumps(na)[:160]}")

head("1) readiness before any work")
s, b = call("/api/agents/ceo/readiness/retry", {})
a = b.get("assessment") or b
print(f"   CEO: {s} {a.get('status')} score={a.get('score')}")

head("2) the brief becomes a project with a real team")
s, b = call("/api/projects", {"goal": BRIEF, "name": "Laylat al-Qadr campaign",
                              "execution_mode": "local", "workflow_mode": "departmental"})
pid = (b.get("project") or {}).get("project_id")
print(f"   {s} project={pid}")
assert pid, b

for _ in range(200):
    s, b = call(f"/api/projects/{pid}")
    p = b.get("project") or {}
    if p.get("status") not in {"queued", "running", "planning", "draft"}:
        break
    time.sleep(3)
print(f"   final status : {p.get('status')}")
print(f"   stop reason  : {p.get('stop_reason') or p.get('summary', '')[:120]}")
print(f"   team         : {p.get('team')}")

stages = ((p.get("metadata") or {}).get("departmental") or {}).get("stages") or []
print(f"   units        : {len(stages)}")
for st in stages:
    print(f"     {st['name']:14} {st['status']:10} producer={st['producer']:20} "
          f"reviews={len(st.get('reviews') or [])}")

head("3) what each unit actually wrote")
names = {}
s, b = call("/api/agents")
for ag in b["agents"]:
    names[ag["agent_id"]] = ag["name"]

for st in stages:
    aid = st.get("approved_artifact_id") or st.get("artifact_id")
    if not aid:
        print(f"   {st['name']}: NO ARTIFACT")
        continue
    s, art = call(f"/api/projects/{pid}/artifacts/{aid}")
    art = art if "content" in art else (art.get("artifact") or {})
    content = art.get("content") or ""
    print(f"\n   --- {st['name']} (author {art.get('author')}) {len(content)} chars ---")
    print("   " + content[:400].replace("\n", "\n   "))

head("4) the final report")
s, rep = call(f"/api/projects/{pid}/report")
print((rep.get("report") or rep.get("content") or json.dumps(rep))[:900])

head("5) BANNER: an image through the media studio, proposed by the designer")
s, b = call("/api/media/jobs/propose", {
    "agent_id": "ux_designer", "project_id": pid, "kind": "image",
    "request": "Vertical poster banner for the Laylat al-Qadr book: indigo cover, gold "
               "lettering, dark desk, warm lamp, space for a Persian headline at the top",
    "width": 1024, "height": 1024})
print(f"   propose: {s}")
job = b.get("job") or {}
print(f"   job    : {job.get('job_id')} status={job.get('status')}")
print(f"   spec   : {json.dumps(b.get('proposal') or {})[:200]}")
if job.get("job_id"):
    s, b = call(f"/api/media/jobs/{job['job_id']}/start", {"confirmed": True})
    print(f"   start  : {s} status={(b.get('job') or {}).get('status')}")
    for _ in range(60):
        s, b = call(f"/api/media/jobs/{job['job_id']}")
        j = b.get("job") or {}
        if j.get("status") not in {"queued", "running"}:
            break
        time.sleep(2)
    print(f"   result : {j.get('status')} files={j.get('files') or []}")
    print(f"   error  : {(j.get('error') or 'none')[:160]}")
    for name in j.get("files") or []:
        url = B + f"/api/media/jobs/{job['job_id']}/file/{name}"
        req = urllib.request.Request(url, headers={"X-Founder-Token": T})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            sig = data[:8]
            print(f"   bytes  : {name} {len(data)} bytes head={sig!r} is_png={sig == PNG_SIG}")
            open(f"/tmp/banner_{name}", "wb").write(data)
        except Exception as e:
            print(f"   download failed: {e}")

head("6) VIDEO: a short clip through the same studio")
s, b = call("/api/media/jobs/propose", {
    "agent_id": "marketing_specialist", "project_id": pid, "kind": "video",
    "request": "6-second teaser: slow push-in on the closed book at night, warm lamp, "
               "gold lettering catching the light, no people",
    "width": 768, "height": 768, "frames": 33})
print(f"   propose: {s}")
job = b.get("job") or {}
print(f"   job    : {job.get('job_id')} status={job.get('status')}")
print(f"   spec   : {json.dumps(b.get('proposal') or {})[:200]}")
if job.get("job_id"):
    s, b = call(f"/api/media/jobs/{job['job_id']}/start", {"confirmed": True})
    print(f"   start  : {s} status={(b.get('job') or {}).get('status')}")
    for _ in range(60):
        s, b = call(f"/api/media/jobs/{job['job_id']}")
        j = b.get("job") or {}
        if j.get("status") not in {"queued", "running"}:
            break
        time.sleep(2)
    print(f"   result : {j.get('status')} files={j.get('files') or []}")
    print(f"   error  : {(j.get('error') or 'none')[:160]}")
    for name in j.get("files") or []:
        url = B + f"/api/media/jobs/{job['job_id']}/file/{name}"
        req = urllib.request.Request(url, headers={"X-Founder-Token": T})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            print(f"   bytes  : {name} {len(data)} bytes")
            open(f"/tmp/teaser_{name}", "wb").write(data)
        except Exception as e:
            print(f"   download failed: {e}")

head("7) EXHIBITION STAND: scene -> execute -> verified files")
s, b = call("/api/native-apps/blender/prepare", {
    "agent_id": "ux_designer", "project_id": pid,
    "brief": "3x3m stand: indigo back wall, gold title at eye height, cream reading table, spotlight"})
print(f"   prepare: {s}")
nj = b.get("job") or {}
print(f"   job    : {nj.get('job_id')} status={nj.get('status')}")
scene = nj.get("scene") or {}
print(f"   scene  : title={(scene.get('title'))!r} objects={len(scene.get('objects') or [])} "
      f"background={scene.get('background')}")
if nj.get("job_id"):
    s, b = call(f"/api/native-apps/jobs/{nj['job_id']}/run", {"confirmed": True})
    print(f"   run    : {s}")
    for _ in range(40):
        s, b = call(f"/api/native-apps/jobs/{nj['job_id']}")
        j = b.get("job") or {}
        if j.get("status") not in {"prepared", "running", "queued"}:
            break
        time.sleep(2)
    print(f"   result : {j.get('status')} files={j.get('files')}")
    print(f"   error  : {(j.get('error') or 'none')[:160]}")
    for name in j.get("files") or []:
        import pathlib
        path = pathlib.Path("/tmp/agencytest/native-jobs") / nj["job_id"] / name
        if path.exists():
            data = path.read_bytes()
            ok = data.startswith(b"BLENDER") if name.endswith(".blend") else data[:8] == PNG_SIG
            print(f"   file   : {name} {len(data)} bytes valid={ok}")

head("8) founder can see the rooms and the money")
s, rooms = call(f"/api/projects/{pid}/rooms")
print(f"   rooms: {[(r['name'], r['kind'], len(r['members'])) for r in (rooms.get('rooms') or [])]}")
s, dash = call("/api/dashboard")
u = dash.get("usage") or {}
print(f"   usage: {u.get('calls')} calls, in={u.get('tokens_in')} out={u.get('tokens_out')} "
      f"simulated_calls={u.get('simulated_calls')}")

print("\n" + "=" * 74)
print("DONE")