"""Downloads a public linux/amd64 image on the host into an OCI archive. For machines where Docker's own DNS fails.
Usage: fetch_image.py registry/repo:tag out.tar   Every blob is checked against its SHA-256 digest."""
import hashlib, io, json, re, sys, tarfile, time, urllib.error, urllib.request
ref, out = sys.argv[1:]; host, rest = ref.split("/", 1); repo, tag = rest.rsplit(":", 1); token = ""
TYPES = ",".join(("application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
                  "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"))
def get(path):
    global token
    for attempt in range(5):
        r = urllib.request.Request(f"https://{host}/v2/{repo}/{path}", headers={"Accept": TYPES})
        if token: r.add_unredirected_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(r, timeout=30) as x: data = x.read()
        except urllib.error.HTTPError as e:
            if e.code != 401: raise
            f = dict(re.findall(r'(\w+)="([^"]*)"', e.headers["WWW-Authenticate"])); q = "&".join(f"{k}={f[k]}" for k in ("service", "scope") if k in f)
            j = json.load(urllib.request.urlopen(f["realm"] + (("&" if "?" in f["realm"] else "?") + q if q else ""), timeout=30)); token = j.get("token") or j["access_token"]; continue
        except OSError: time.sleep(2); continue
        want = path.rsplit("/", 1)[1]
        if want.startswith("sha256:") and hashlib.sha256(data).hexdigest() != want[7:]: raise SystemExit("digest mismatch " + want)
        return data
    raise SystemExit("could not download " + path)
raw = get("manifests/" + tag); m = json.loads(raw)
if "manifests" in m:
    d = next(x["digest"] for x in m["manifests"] if x["platform"]["os"] == "linux" and x["platform"]["architecture"] == "amd64")
    raw = get("manifests/" + d); m = json.loads(raw)
dig = "sha256:" + hashlib.sha256(raw).hexdigest()
with tarfile.open(out, "w") as t:
    def add(name, data): i = tarfile.TarInfo(name); i.size = len(data); t.addfile(i, io.BytesIO(data))
    add("oci-layout", b'{"imageLayoutVersion":"1.0.0"}'); add("blobs/sha256/" + dig[7:], raw)
    for b in {x["digest"]: x for x in [m["config"], *m["layers"]]}: add("blobs/sha256/" + b[7:], get("blobs/" + b))
    add("index.json", json.dumps({"schemaVersion": 2, "manifests": [{"mediaType": m.get("mediaType", "application/vnd.oci.image.manifest.v1+json"),
        "digest": dig, "size": len(raw), "annotations": {"io.containerd.image.name": ref, "org.opencontainers.image.ref.name": tag}}]}).encode())
print("saved", ref, dig)
