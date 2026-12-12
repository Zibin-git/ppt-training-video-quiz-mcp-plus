# -*- coding: utf-8 -*-
"""TCR personal-edition tag cleanup: keep the newest N tags, delete the rest.

Called from GitHub Actions after each image push, so the repo never hits the
personal-edition 100-tag quota (we budget 50).

Required env:
  TENCENTCLOUD_SECRET_ID / TENCENTCLOUD_SECRET_KEY
      Tencent Cloud API key (CAM). NOTE: this is NOT the docker-login
      password of the registry — it is a separate API credential. Grant the
      key only the two personal-edition actions:
      DescribeImagePersonal + DeleteImagePersonal.

Usage:
  python tcr_cleanup.py --repo <namespace>/<repo> [--keep 50]
                        [--protect latest] [--protect v*]

Frequency limits: DescribeImagePersonal 30/s, DeleteImagePersonal 20/s —
we stay well below both with a small sleep between deletes.
"""
import argparse
import fnmatch
import os
import sys
import time

from tencentcloud.common import credential
from tencentcloud.tcr.v20190924 import models, tcr_client

KEEP_DEFAULT = 50
DELETE_INTERVAL = 0.15  # seconds, respects the 20/s limit


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True,
                    help="repository name: <namespace>/<repo>")
    ap.add_argument("--keep", type=int, default=KEEP_DEFAULT,
                    help="max tags to keep, excluding protected (default 50)")
    ap.add_argument("--protect", action="append", default=["latest"],
                    help="tag pattern to never delete (fnmatch), repeatable")
    ap.add_argument("--region", default="ap-guangzhou")
    return ap.parse_args()


def main():
    args = parse_args()
    secret_id = os.environ.get("TENCENTCLOUD_SECRET_ID", "").strip()
    secret_key = os.environ.get("TENCENTCLOUD_SECRET_KEY", "").strip()
    if not (secret_id and secret_key):
        print("SKIP: TENCENTCLOUD_SECRET_ID/KEY not set (cleanup disabled)")
        return 0

    cred = credential.Credential(secret_id, secret_key)
    client = tcr_client.TcrClient(cred, args.region)

    # 1. List all tags of this repo
    req = models.DescribeImagePersonalRequest()
    req.RepoName = args.repo
    resp = client.DescribeImagePersonal(req)
    tags = [
        {"tag": t.Tag, "created": t.CreateTime or ""}
        for t in (resp.TagInfoList or [])
    ]
    print("repo %s has %d tags" % (args.repo, len(tags)))
    if len(tags) <= args.keep:
        print("within budget (%d <= %d), nothing to do" % (len(tags), args.keep))
        return 0

    # 2. Newest first; protected tags are pinned at the front and never count
    def protected(t):
        return any(fnmatch.fnmatch(t["tag"], p) for p in args.protect)

    pinned = [t for t in tags if protected(t)]
    ordinary = sorted((t for t in tags if not protected(t)),
                      key=lambda t: t["created"], reverse=True)

    # 3. Everything beyond the budget (oldest first) gets deleted
    doomed = [t["tag"] for t in ordinary[args.keep - len(pinned):] if args.keep - len(pinned) >= 0]
    if len(pinned) > args.keep:
        print("WARNING: protected tags (%d) alone exceed --keep %d"
              % (len(pinned), args.keep))
        doomed = [t["tag"] for t in ordinary]
    if not doomed:
        print("nothing outside the budget after protection rules")
        return 0

    print("deleting %d old tags: %s ... %s"
          % (len(doomed), doomed[0], doomed[-1]))
    failed = []
    for tag in doomed:
        req = models.DeleteImagePersonalRequest()
        req.RepoName = args.repo
        req.Tag = tag
        try:
            client.DeleteImagePersonal(req)
            print("  deleted %s" % tag)
        except Exception as exc:  # noqa: BLE001
            failed.append(tag)
            print("  FAILED %s: %s" % (tag, str(exc)[:120]))
        time.sleep(DELETE_INTERVAL)

    print("done: %d deleted, %d failed" % (len(doomed) - len(failed), len(failed)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
