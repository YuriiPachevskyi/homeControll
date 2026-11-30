#!/usr/bin/env python3
"""jf.yuriip4 @bizon_wake: when Bizon itself answers (bizon_wake.host_up, its SSH port) but Jellyfin does
not (a container restart), only wait for Jellyfin: no WoL webhook, no "Wake" entry on the Bizon card.
Applied to the live NPM advanced config (API) and to the template in homeControll packages.
Idempotent (marker yp-alive). Needs host_up in bizon_jellyfin_nginx_http_top.conf (deployed first)."""
import json, os, subprocess, sys, tempfile

PK = os.path.expanduser("~/docker/homeControll/configuration/packages")
A = '''    local passive = worker[ngx.var.uri:lower()]
    if not passive then'''
B = '''    local passive = worker[ngx.var.uri:lower()]
    -- yp-alive: Bizon answers, only Jellyfin is restarting: wait for it, do not wake (bizon_wake.host_up)
    if not passive and b.host_up() then passive = "alive" end
    if not passive then'''
A2 = '''    local deadline = ngx.now() + (passive and 15 or 45)'''
B2 = '''    local deadline = ngx.now() + ((passive == true) and 15 or 45)'''


def apply(text, what):
    if "yp-alive" in text:
        print(what + ": already patched")
        return None
    for a, b in ((A, B), (A2, B2)):
        assert text.count(a) == 1, "%s: %r found %d times" % (what, a[:40], text.count(a))
        text = text.replace(a, b)
    return text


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
    """Runs MJS inside the NPM container (its own API, a short-lived admin token)."""
    src = "const P = " + json.dumps(params) + ";\n" + MJS
    fd, tmp = tempfile.mkstemp(suffix=".mjs"); os.write(fd, src.encode()); os.close(fd)
    try:
        subprocess.run(["docker", "cp", tmp, "nginx:/app/zz-alive.mjs"], check=True)
        p = subprocess.run(["docker", "exec", "-w", "/app", "nginx", "node", "zz-alive.mjs"], capture_output=True, text=True)
    finally:
        os.unlink(tmp)
        subprocess.run(["docker", "exec", "nginx", "rm", "-f", "/app/zz-alive.mjs"])
    return json.loads([l for l in p.stdout.splitlines() if l.startswith("{")][-1])

p = os.path.join(PK, "bizon_jellyfin_nginx.conf")
t = apply(open(p).read(), "template")
if t is not None:
    open(p, "w").write(t)
    print("template: patched")

cur = npm({"get": True})
new = apply(cur["adv"], "NPM host %d" % cur["id"])
if new is not None:
    bak = os.path.expanduser("~/.cache/npm-host-%d-adv.bak-20261130-alive.conf" % cur["id"])
    if not os.path.exists(bak):
        open(bak, "w").write(cur["adv"])
    r = npm({"adv": new})
    t = subprocess.run(["docker", "exec", "nginx", "nginx", "-t"], capture_output=True, text=True)
    ok = "successful" in t.stderr + t.stdout
    print("NPM host", r["id"], "status", r["status"], "nginx -t", "ok" if ok else "FAILED")
    if r["status"] != 200 or not ok:
        npm({"adv": cur["adv"]})
        sys.exit("reverted to the previous advanced config")
