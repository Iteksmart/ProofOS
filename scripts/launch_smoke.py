"""Launch smoke test against the live public site (set PROOFOS_URL to test another). Uses a throwaway workspace; never pays; prints no secrets."""
import secrets
import time

import httpx

import os

BASE = os.getenv("PROOFOS_URL", "https://proofos.itechsmart.dev").rstrip("/")
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""))


c = httpx.Client(base_url=BASE, timeout=60, follow_redirects=False)

# Public pages
for path, needle in [("/", "Run every endpoint"), ("/value.html", "What ProofOS is worth"), ("/terms.html", "Terms of service"),
                     ("/privacy.html", "Privacy policy"), ("/refunds.html", "Refunds"), ("/dpa.html", "Data processing"), ("/app", "<div id=\"root\"")]:
    r = c.get(path)
    check(f"page {path}", r.status_code == 200 and needle in r.text, str(r.status_code))
check("API docs hidden", c.get("/docs").status_code == 404)
check("content security policy sent", "content-security-policy" in {k.lower() for k in c.get("/").headers})

# Sign-up and sign-in
email = f"launch-check-{int(time.time())}@e2e-test.dev"
password = secrets.token_urlsafe(18)
r = c.post("/v1/auth/bootstrap", json={"name": f"Launch check {int(time.time())}", "email": email, "password": password})
check("sign-up creates a workspace", r.status_code in (200, 201), str(r.status_code))
token = r.json().get("access_token", "")
org_id = r.json().get("org_id") or r.json().get("org", {}).get("id")
r = c.post("/v1/auth/login", json={"email": email, "password": password})
check("sign-in", r.status_code == 200 and r.json().get("access_token"), str(r.status_code))
check("wrong password refused", c.post("/v1/auth/login", json={"email": email, "password": "x" * 14}).status_code in (400, 401))
h = {"Authorization": f"Bearer {token}"}

plan = c.get("/v1/plans/current", headers=h).json()
org_id = org_id or plan.get("org_id")
check("new workspace is on Community, 25 endpoints", plan.get("plan") == "community" and plan.get("endpoint_limit") == 25, plan.get("plan"))
check("plan catalogue", len(c.get("/v1/plans/catalogue").json().get("plans", [])) == 4)

# Endpoints and agent
r = c.post("/v1/devices", headers=h, json={"org_id": org_id, "hostname": "launch-check-01", "os": "Linux"})
check("register an endpoint", r.status_code in (200, 201), str(r.status_code))
dev = r.json()
key = c.get("/v1/agent/server-key").json()
check("agent install address is public", key.get("agent_url") == BASE, key.get("agent_url"))
check("agent download", c.head("/v1/agent/download").status_code in (200, 405) or c.get("/v1/agent/download").status_code == 200)

# Billing (creates a real, unpaid Stripe checkout session that expires on its own)
r = c.post("/v1/plans/checkout", headers=h, json={"plan": "essentials", "endpoints": 30})
check("Stripe checkout session", r.status_code == 200 and r.json().get("url", "").startswith("https://checkout.stripe.com/"), str(r.status_code))
check("forged Stripe webhook refused", c.post("/v1/plans/stripe/webhook", content=b"{}", headers={"Stripe-Signature": "t=1,v1=00"}).status_code == 400)

# Security and AI
r = c.get("/v1/vulnerabilities", headers=h)
check("vulnerabilities with CISA KEV", r.status_code == 200 and r.json().get("kev_available") is True, f"KEV {r.json().get('kev_catalog')}")
r = c.post(f"/v1/ai/investigate/{dev['id']}", headers=h, json={})
check("investigation with recent changes", r.status_code == 200 and "recent_changes" in r.json().get("evidence", {}), r.json().get("engine", ""))
r = c.post("/v1/ai/security/assess", headers=h, json={}, timeout=180)
check("security review is a Professional feature (Community gets the upgrade prompt)", r.status_code == 402, str(r.status_code))

# Proof
proofs = c.get("/v1/proof?limit=20", headers=h).json()
check("actions recorded as proof", len(proofs) >= 3, f"{len(proofs)} records")
if proofs:
    v = c.get(f"/v1/proof/verify/{proofs[0]['id']}", headers=h)
    check("proof record verifies", v.status_code == 200 and (v.json().get("verified") or v.json().get("valid")), str(v.status_code))

# Isolation: another tenant cannot see this one
other = c.post("/v1/auth/bootstrap", json={"name": f"Launch check other {int(time.time())}"}).json()
oh = {"Authorization": f"Bearer {other.get('access_token', '')}"}
check("tenants are isolated", c.post(f"/v1/ai/investigate/{dev['id']}", headers=oh, json={}).status_code == 404)

print(f"\n{sum(ok for _, ok in results)} of {len(results)} passed")
