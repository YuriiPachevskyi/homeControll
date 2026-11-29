#!/usr/bin/env python3
"""Count active video streams on jf.yuriip4 (rpi4 NPM host of bizon Jellyfin) for HA autosuspend.
A direct static stream (Lampa "Jellyfin Yurii" -> inner player / ViMu) is not "now playing" in Jellyfin, so
bizon would suspend mid-film. nginx marks a /Videos/ request active while bytes flow; /__bizon_streams (local
only) returns how many were active within 60 s. Applied to the live NPM advanced config (API) and to the
templates in homeControll packages. Idempotent (marker yp-streams)."""
import json, os, subprocess, sys, tempfile

PK = os.path.expanduser("~/docker/homeControll/configuration/packages")
ACCESS_A = '''access_by_lua_block {
  local uri = ngx.var.uri
'''
ACCESS_B = ACCESS_A + '''  -- yp-streams: a video request; body_filter marks it active while bytes flow (bizon autosuspend)
  if uri:find("^/[Vv]ideos/") then ngx.ctx.ypv = true end
'''
BODY_A = '''body_filter_by_lua_block {
'''
BODY_B = BODY_A + '''  -- yp-streams: refresh this stream's mark at most every 10 s while data is sent
  if ngx.ctx.ypv and ngx.arg[1] and #ngx.arg[1] > 0 then
    local now = ngx.now()
    if now - (ngx.ctx.ypv_t or 0) > 10 then
      ngx.ctx.ypv_t = now
      ngx.shared.bizon_wake:set("stream:" .. ngx.var.request_id, now, 120)
    end
  end
'''
LOC_A = '''location = /__bizon_wake {'''
LOC_B = '''# yp-streams: active video streams (bytes within 60 s) for HA autosuspend (sensor.bizon_video_streams):
# a direct static stream (Lampa / ViMu) does not show up as "now playing" in Jellyfin. Local only.
location = /__bizon_streams {
  allow 127.0.0.1;
  allow ::1;
  deny all;
  default_type text/plain;
  content_by_lua_block {
    local d, now, n = ngx.shared.bizon_wake, ngx.now(), 0
    for _, k in ipairs(d:get_keys(0)) do
      if k:sub(1, 7) == "stream:" and (d:get(k) or 0) > now - 60 then n = n + 1 end
    end
    ngx.say(n)
  }
}
''' + LOC_A

PAIRS = [(ACCESS_A, ACCESS_B), (BODY_A, BODY_B), (LOC_A, LOC_B)]


def apply(text, pairs, what):
    if "yp-streams" in text:
        print(what + ": already patched")
        return None
    for a, b in pairs:
        assert text.count(a) == 1, "%s: %r found %d times" % (what, a[:40], text.count(a))
        text = text.replace(a, b)
    return text


# 1) templates in git
for f, pairs in (("bizon_jellyfin_qc_nginx.conf", PAIRS[:2]), ("bizon_jellyfin_nginx.conf", PAIRS[2:])):
    p = os.path.join(PK, f)
    t = apply(open(p).read(), pairs, f)
    if t is not None:
        open(p, "w").write(t)
        print(f + ": patched")

# 2) live NPM advanced config of jf.yuriip4 (regenerates 12.conf + reloads nginx)
MJS = r'''
import T from "./models/token.js";
const { token } = await T().create({ iss: "api", attrs: { id: 1 }, scope: ["user"], expiresIn: "1h" });
const H = { Authorization: "Bearer " + token, "Content-Type": "application/json" };
const hosts = await (await fetch("http://127.0.0.1:81/api/nginx/proxy-hosts", { headers: H })).json();
const h = hosts.find(x => x.domain_names.includes("jf.yuriip4.duckdns.org"));
if (P.get) { console.log(JSON.stringify({ id: h.id, adv: h.advanced_config })); process.exit(0); }
const r = await fetch(`http://127.0.0.1:81/api/nginx/proxy-hosts/${h.id}`, { method: "PUT", headers: H, body: JSON.stringify({ advanced_config: P.adv }) });
console.log(JSON.stringify({ id: h.id, status: r.status }));
process.exit(0);
'''


def npm(params):
    src = "const P = " + json.dumps(params) + ";\n" + MJS
    fd, tmp = tempfile.mkstemp(suffix=".mjs"); os.write(fd, src.encode()); os.close(fd)
    try:
        subprocess.run(["docker", "cp", tmp, "nginx:/app/zz-streams.mjs"], check=True)
        p = subprocess.run(["docker", "exec", "-w", "/app", "nginx", "node", "zz-streams.mjs"], capture_output=True, text=True)
    finally:
        os.unlink(tmp)
        subprocess.run(["docker", "exec", "nginx", "rm", "-f", "/app/zz-streams.mjs"])
    return json.loads([l for l in p.stdout.splitlines() if l.startswith("{")][-1])


cur = npm({"get": True})
new = apply(cur["adv"], PAIRS, "NPM host %d" % cur["id"])
if new is not None:
    bak = os.path.expanduser("~/.cache/npm-host-%d-adv.bak-20261129-streams.conf" % cur["id"])
    if not os.path.exists(bak):
        open(bak, "w").write(cur["adv"])
    r = npm({"adv": new})
    t = subprocess.run(["docker", "exec", "nginx", "nginx", "-t"], capture_output=True, text=True)
    ok = "successful" in t.stderr + t.stdout
    print("NPM host", r["id"], "status", r["status"], "nginx -t", "ok" if ok else "FAILED")
    if r["status"] != 200 or not ok:
        npm({"adv": cur["adv"]})
        sys.exit("reverted to the previous advanced config")
