import argparse
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
import subprocess
from time import time
from pathlib import Path

from render import HERE, REPOSITORY_DIRECTORY, SIZES, campaign_id


WRANGLER = REPOSITORY_DIRECTORY / "node_modules/wrangler/bin/wrangler.js"
BUCKET = "firelands-current-media"
TARGETING = ("placements", "sections", "weight", "starts_on", "ends_on", "impression_cap", "terms")


def sql_value(value):
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + value.replace("'", "''") + "'"


def insert(table, fields):
    return f"INSERT INTO {table} ({', '.join(fields)}) VALUES ({', '.join(map(sql_value, fields.values()))});"


def population_query(campaigns):
    ids = ", ".join(sql_value(ad["business_id"]) for ad in campaigns)
    targeting = ", ".join(f"a.{column}" for column in TARGETING)
    return f"""
        SELECT b.id AS business_id, b.name AS brand, b.status AS business_status,
               a.id, a.name, a.status, a.href, {targeting}
        FROM businesses b JOIN ads a ON a.business_id = b.id
        WHERE b.id IN ({ids})
    """


def sql_for(campaigns, before, now):
    statements = []
    for ad in campaigns:
        old = next(row for row in before if row["id"] == ad["old_id"])
        name = f"{ad['brand']} / {ad['title']}"
        statements.append(insert("ads", {
            "id": ad["id"], "business_id": ad["business_id"], "name": name, "status": "active",
            "headline": ad["title"], "body": ad["body"], "cta": "Listen now", "href": ad["href"],
            "theme_bg": ad["bg"], "theme_fg": ad["fg"], "theme_accent": ad["accent"],
            **{column: old[column] for column in TARGETING}, "created_at": now, "updated_at": now,
        }))

        def audit(action, label, detail, ad_id=None, media_id=None):
            statements.append(insert("admin_audit_log", {
                "id": campaign_id(f"{ad['slug']}/{action}/{ad_id or media_id}"),
                "actor_name": "Codex (user-requested)", "target_business_id": ad["business_id"],
                "target_ad_id": ad_id, "target_media_id": media_id, "target_label": label,
                "action": action, "detail": detail, "created_at": now,
            }))

        audit("ad-create", ad["brand"], f"{name} — replaces {ad['old_title']}", ad_id=ad["id"])
        for image in ad["images"]:
            filename = (HERE / image["file"]).name
            statements.append(insert("media", {
                "id": image["media_id"], "object_key": image["key"], "content_type": "image/webp",
                "width": image["width"] * 2, "height": image["height"] * 2, "bytes": image["bytes"],
                "filename": filename, "alt": f"{ad['brand']} — {ad['title']}. Listen now.",
                "caption": "", "credit": f"Supplied by {ad['brand']}",
                "source": f"Album cover supplied by the advertiser. Source artwork: {ad['cover']}",
                "created_at": now, "updated_at": now,
            }))
            statements.append(insert("ad_images", {
                "ad_id": ad["id"], "size": image["size"], "object_key": image["key"], "content_type": "image/webp",
                "width": image["width"], "height": image["height"], "media_id": image["media_id"], "created_at": now,
            }))
            audit("media-upload", filename, f"{image['size']} banner for {name}", media_id=image["media_id"])
        statements.append(
            f"UPDATE ads SET status = 'paused', updated_at = {now} "
            f"WHERE id = {sql_value(ad['old_id'])} AND status = 'active';"
        )
        audit("ad-pause", ad["brand"], f"{old['name']} — replaced by {ad['title']}", ad_id=ad["old_id"])
    return "\n".join(statements) + "\n"


def wrangler(*args):
    result = subprocess.run(["node", str(WRANGLER), *args], cwd=REPOSITORY_DIRECTORY, capture_output=True, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(result.stderr + result.stdout)
    return result.stdout


def d1(location, sql):
    output = wrangler("d1", "execute", "DB", f"--{location}", "--command", sql, "--json")
    return json.loads(output)[0]["results"]


def images_query(campaigns):
    ids = ", ".join(sql_value(ad["id"]) for ad in campaigns)
    return f"""
        SELECT i.ad_id, i.size, i.object_key, i.width, i.height, m.id AS media_id,
               m.object_key AS media_key, m.width AS media_width, m.height AS media_height, m.bytes
        FROM ad_images i JOIN media m ON m.id = i.media_id
        WHERE i.ad_id IN ({ids})
    """


def verify(campaigns, rows, images):
    by_id = {row["id"]: row for row in rows}
    by_size = {(image["ad_id"], image["size"]): image for image in images}
    for ad in campaigns:
        old, new = by_id[ad["old_id"]], by_id[ad["id"]]
        if (old["status"], new["status"], new["href"], new["business_id"], new["name"], new["business_status"]) != (
            "paused", "active", ad["href"], ad["business_id"], f"{ad['brand']} / {ad['title']}", "active",
        ) or any(new[column] != old[column] for column in TARGETING):
            raise ValueError(f"Campaign state failed verification: {ad['title']}")
        for expected in ad["images"]:
            actual = by_size[(ad["id"], expected["size"])]
            if (
                actual["media_id"], actual["object_key"], actual["media_key"], actual["width"], actual["height"],
                actual["media_width"], actual["media_height"], actual["bytes"],
            ) != (
                expected["media_id"], expected["key"], expected["key"], expected["width"], expected["height"],
                expected["width"] * 2, expected["height"] * 2, expected["bytes"],
            ):
                raise ValueError(f"Media reference failed verification: {expected['file']}")


def publish(location, campaigns, state_path):
    query = population_query(campaigns)
    image_query = images_query(campaigns)
    before = d1(location, query)
    old_ids = {ad["old_id"] for ad in campaigns}
    all_ids = old_ids | {ad["id"] for ad in campaigns}
    existing = {row["id"]: row for row in before}
    if set(existing) == all_ids:
        verify(campaigns, before, d1(location, image_query))
    else:
        if set(existing) != old_ids:
            raise ValueError(f"Current {location} campaigns differ from the expected active ads")
        for ad in campaigns:
            row = existing[ad["old_id"]]
            if (row["business_id"], row["brand"], row["business_status"], row["name"], row["status"]) != (
                ad["business_id"], ad["brand"], "active", f"{ad['brand']} / {ad['old_title']}", "active",
            ):
                raise ValueError(f"Unexpected {location} campaign state: {row['name']}")
        now = int(time() * 1000)
        sql = sql_for(campaigns, before, now)
        sql_path = HERE / f"publish-{location}.sql"
        sql_path.write_text(sql, encoding="utf-8")

        # Rehearse the exact statements against the local schema and existing campaign rows.
        db_dir = REPOSITORY_DIRECTORY / ".wrangler/state/v3/d1/miniflare-D1DatabaseObject"
        (db_path,) = [file for file in db_dir.glob("*.sqlite") if file.name != "metadata.sqlite"]
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as local:
            with closing(sqlite3.connect(":memory:")) as rehearsal:
                local.backup(rehearsal)
                rehearsal.row_factory = sqlite3.Row
                rehearsal.execute("PRAGMA foreign_keys = ON")
                rehearsal.executescript(sql)
                verify(campaigns, rehearsal.execute(query), rehearsal.execute(image_query))

        for ad in campaigns:
            for image in ad["images"]:
                wrangler("r2", "object", "put", f"{BUCKET}/{image['key']}", f"--{location}",
                         "--file", str(HERE / image["file"]), "--content-type", "image/webp", "--force")
                print(f"Uploaded {location} {image['file']}", flush=True)
        wrangler("d1", "execute", "DB", f"--{location}", "--file", str(sql_path), "--yes")
        verify(campaigns, d1(location, query), d1(location, image_query))

    if location == "remote":
        subprocess.run(["node", str(Path(__file__).with_name("verify-live.mjs"))], check=True)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    state[location] = {"verified_at": int(time() * 1000), "active": sorted(all_ids - old_ids), "paused": sorted(old_ids)}
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {location}: two replacement ads active, eight images linked, two previous ads paused.")


def main():
    parser = argparse.ArgumentParser(description="Publish the December album ad refresh.")
    parser.add_argument("location", choices=["local", "remote"])
    args = parser.parse_args()
    campaigns = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    for ad in campaigns:
        if {image["size"] for image in ad["images"]} != set(SIZES) or len(ad["images"]) != len(SIZES):
            raise ValueError(f"Missing or duplicate banner sizes: {ad['title']}")
        for image in ad["images"]:
            data = (HERE / image["file"]).read_bytes()
            if len(data) != image["bytes"] or sha256(data).hexdigest() != image["sha256"]:
                raise ValueError(f"Unexpected image content: {image['file']}")
    publish(args.location, campaigns, HERE / "deployment.json")


if __name__ == "__main__":
    main()
