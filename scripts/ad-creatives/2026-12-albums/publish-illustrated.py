import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import time

from publish import HERE, campaign_id, d1, images_query, insert, population_query, sql_value, verify, wrangler, BUCKET


DIRECTORY = HERE / "illustrated"


def main():
    parser = argparse.ArgumentParser(description="Swap in the illustrated album banners on the current campaigns.")
    parser.add_argument("location", choices=["local", "remote"])
    location = parser.parse_args().location
    campaigns = json.loads((DIRECTORY / "manifest.json").read_text(encoding="utf-8"))
    previous = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    query = images_query(campaigns)
    population = d1(location, population_query(campaigns))
    current = d1(location, query)
    new_media = {image["media_id"] for ad in campaigns for image in ad["images"]}

    if {row["media_id"] for row in current} != new_media:
        # Match the exact currently published banners before replacing any of them.
        verify(previous, population, current)
        now = int(time() * 1000)
        sql = []
        for ad in campaigns:
            for image in ad["images"]:
                filename = Path(image["file"]).name
                data = (HERE / image["file"]).read_bytes()
                if len(data) != image["bytes"] or len(data) >= 1024 * 1024 or sha256(data).hexdigest() != image["sha256"]:
                    raise ValueError(f"Invalid export: {filename}")
                sql.append(insert("media", {
                    "id": image["media_id"], "object_key": image["key"], "content_type": "image/webp",
                    "width": image["width"] * 2, "height": image["height"] * 2, "bytes": image["bytes"],
                    "filename": filename, "alt": f"{ad['brand']} — {ad['title']}. Listen now.", "caption": "",
                    "credit": f"Firelands Current, based on album artwork supplied by {ad['brand']}",
                    "source": f"ImageGen campaign artwork inspired by {ad['brand']}'s supplied album cover",
                    "created_at": now, "updated_at": now,
                }))
                sql.append(
                    f"UPDATE ad_images SET object_key = {sql_value(image['key'])}, "
                    f"media_id = {sql_value(image['media_id'])} "
                    f"WHERE ad_id = {sql_value(ad['id'])} AND size = {sql_value(image['size'])};"
                )
                sql.append(insert("admin_audit_log", {
                    "id": campaign_id(f"illustrated/{image['media_id']}"), "actor_name": "Codex (user-requested)",
                    "target_business_id": ad["business_id"], "target_media_id": image["media_id"],
                    "target_label": filename, "action": "media-upload", "detail": "Illustrated album banner",
                    "created_at": now,
                }))
            sql.append(f"UPDATE ads SET updated_at = {now} WHERE id = {sql_value(ad['id'])};")
            sql.append(insert("admin_audit_log", {
                "id": campaign_id(f"illustrated/{ad['id']}"), "actor_name": "Codex (user-requested)",
                "target_business_id": ad["business_id"], "target_ad_id": ad["id"], "target_label": ad["brand"],
                "action": "ad-update", "detail": f"{ad['title']} — replaced four banners with illustrated creatives",
                "created_at": now,
            }))
        sql_file = DIRECTORY / f"publish-{location}.sql"
        sql_file.write_text("\n".join(sql) + "\n", encoding="utf-8")
        for ad in campaigns:
            for image in ad["images"]:
                wrangler("r2", "object", "put", f"{BUCKET}/{image['key']}", f"--{location}", "--file",
                         str(HERE / image["file"]), "--content-type", "image/webp", "--force")
                print(f"Uploaded {location} {image['file']}", flush=True)
        wrangler("d1", "execute", "DB", f"--{location}", "--file", str(sql_file), "--yes")
    verify(campaigns, d1(location, population_query(campaigns)), d1(location, query))
    if location == "remote":
        subprocess.run(["node", str(Path(__file__).with_name("verify-live.mjs")), "illustrated"], check=True)
    print(f"Verified eight illustrated banners on the two existing {location} campaigns.")


if __name__ == "__main__":
    main()
