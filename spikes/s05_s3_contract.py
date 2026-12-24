"""Spike S-05: the S3 operations NEXUS relies on (ADR-0009). Prints one line per operation."""
import hashlib, os, sys, time, urllib.error, urllib.request
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ep = os.environ["S3_ENDPOINT"]
s3 = boto3.client("s3", endpoint_url=ep, region_name="us-east-1", aws_access_key_id=os.environ["S3_KEY"],
                  aws_secret_access_key=os.environ["S3_SECRET"], config=Config(
                  signature_version=os.environ.get("S3_SIGNATURE", "s3v4"), s3={"addressing_style": "path"}, retries={"max_attempts": 2}))
B, failed = "nexus-contract", 0
print("signature:", s3.meta.config.signature_version)

def check(name, fn):
    global failed
    try: r = fn(); ok = r is not False; note = "" if r in (True, None) else str(r)
    except Exception as e: ok, note = False, f"{type(e).__name__}: {str(e)[:140]}"
    failed += not ok
    print(("PASS " if ok else "FAIL ") + name + (f"  [{note}]" if note else ""), flush=True)

def code(fn):
    try: fn(); return "accepted"
    except ClientError as e: return e.response["ResponseMetadata"]["HTTPStatusCode"]
    except urllib.error.HTTPError as e: return e.code

def http(url, data=None):
    return urllib.request.urlopen(urllib.request.Request(url, data=data, method="PUT" if data is not None else "GET"), timeout=20).read()

s3.create_bucket(Bucket=B)
body = os.urandom(1 << 20); sha = hashlib.sha256(body).hexdigest()
check("put, get, head", lambda: (s3.put_object(Bucket=B, Key="a/1", Body=body, Metadata={"sha256": sha}),
      s3.get_object(Bucket=B, Key="a/1")["Body"].read() == body and s3.head_object(Bucket=B, Key="a/1")["ContentLength"] == len(body)
      and s3.head_object(Bucket=B, Key="a/1")["Metadata"]["sha256"] == sha)[1])
check("missing object gives 404", lambda: code(lambda: s3.head_object(Bucket=B, Key="none")) == 404)
check("range read", lambda: s3.get_object(Bucket=B, Key="a/1", Range="bytes=100-199")["Body"].read() == body[100:200])
def listing():
    for i in range(25): s3.put_object(Bucket=B, Key=f"l/{i:02}", Body=b"x")
    pages = list(s3.get_paginator("list_objects_v2").paginate(Bucket=B, Prefix="l/", PaginationConfig={"PageSize": 10}))
    return [len(p["Contents"]) for p in pages] == [10, 10, 5]
check("list with pages", listing)
SIZE, PART = 512 << 20, 16 << 20
def multipart():
    block = os.urandom(PART); h = hashlib.sha256(); t = time.monotonic()
    u = s3.create_multipart_upload(Bucket=B, Key="big")["UploadId"]; parts = []
    for n in range(1, SIZE // PART + 1):
        h.update(block); url = s3.generate_presigned_url("upload_part", Params=dict(Bucket=B, Key="big", UploadId=u, PartNumber=n), ExpiresIn=300)
        r = urllib.request.urlopen(urllib.request.Request(url, data=block, method="PUT"), timeout=60); parts.append({"PartNumber": n, "ETag": r.headers["ETag"]})
    invisible = code(lambda: s3.head_object(Bucket=B, Key="big")) == 404
    s3.complete_multipart_upload(Bucket=B, Key="big", UploadId=u, MultipartUpload={"Parts": parts}); up = time.monotonic() - t
    g = hashlib.sha256(); t = time.monotonic()
    for c in s3.get_object(Bucket=B, Key="big")["Body"].iter_chunks(1 << 20): g.update(c)
    if not invisible: raise AssertionError("object visible before completion")
    if g.digest() != h.digest(): raise AssertionError("hash differs")
    return f"512 MiB, up {512/up:.0f} MiB/s, down {512/(time.monotonic()-t):.0f} MiB/s"
check("multipart by signed URLs, invisible until complete", multipart)
def abort():
    u = s3.create_multipart_upload(Bucket=B, Key="gone")["UploadId"]
    s3.upload_part(Bucket=B, Key="gone", UploadId=u, PartNumber=1, Body=b"x" * (5 << 20)); s3.abort_multipart_upload(Bucket=B, Key="gone", UploadId=u)
    return code(lambda: s3.head_object(Bucket=B, Key="gone")) == 404 and not [x for x in s3.list_multipart_uploads(Bucket=B).get("Uploads", []) if x["Key"] == "gone"]
check("aborted multipart leaves nothing", abort)
sign = lambda op, key, exp=60: s3.generate_presigned_url(op, Params=dict(Bucket=B, Key=key), ExpiresIn=exp)
check("signed GET", lambda: http(sign("get_object", "a/1")) == body)
check("signed URL for another key is refused", lambda: code(lambda: http(sign("get_object", "a/1").replace("/a/1", "/l/01"))) == 403)
check("altered signature is refused", lambda: code(lambda: http(sign("get_object", "a/1")[:-4] + "0000")) == 403)
def expired():
    u = sign("get_object", "a/1", 1); time.sleep(2.5); return code(lambda: http(u)) == 403
check("expired signed URL is refused", expired)
check("request without signature is refused", lambda: code(lambda: http(f"{ep}/{B}/a/1")) == 403)
check("signed GET cannot write", lambda: code(lambda: http(sign("get_object", "a/1"), b"evil")) == 403 and s3.get_object(Bucket=B, Key="a/1")["Body"].read() == body)
check("conditional create (If-None-Match), optional", lambda: code(lambda: s3.put_object(Bucket=B, Key="a/1", Body=b"y", IfNoneMatch="*")) == 412)
check("delete many", lambda: (s3.delete_objects(Bucket=B, Delete={"Objects": [{"Key": f"l/{i:02}"} for i in range(25)]}),
      s3.list_objects_v2(Bucket=B, Prefix="l/")["KeyCount"] == 0)[1])
print(f"{failed} failed"); sys.exit(bool(failed))
