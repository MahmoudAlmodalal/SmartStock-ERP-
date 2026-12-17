"""Rebuild the English capture inventory from the verified 17 December 2026 archive.

From the repository root, run with Python 3.10+ and Pillow installed:
    unzip -nq output/SmartStock-ERP-Full-Documentation.zip -d output/market-readiness/archive
    python3 tools/screen_audit.py --sheets

The optional contact sheets are for visual triage. Decode and width checks alone
cannot detect every clipped element, prove operability, or verify server actions.
Run node tools/screen_audit_gallery.mjs with frontend dependencies installed to
check the offline gallery in Chromium. Import the CSV's id column as text.
"""

import argparse
import csv
import hashlib
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output/market-readiness"
ARCHIVE = OUTPUT / "archive"
MATRIX = ROOT / "docs/market-readiness/SCREEN_REVIEW_MATRIX.csv"
MANIFEST_SHA256 = "7384d88e23dd50a2e75d3e3329af12d9c97a9c42d85c1c72d6e0fa5c40338972"
DEVICES = {"Desktop": (1440, 900), "Tablet": (768, 1024), "Mobile": (390, 844)}
PRINT_METHOD = {
    "Pick list": "print_pick_list",
    "Parts list": "print_build_pick_list",
    "Delivery note": "print_delivery_note",
    "Invoice": "print_invoice",
}

# Notes from the visual pass over sheets 01–23 for this exact manifest. Empty
# notes mean no additional finding recorded, never a functional or visual pass.
FULL_SIZE_NOTES = {
    ("X0021", "Desktop"): "Order source is truncated inside the narrow first row.",
    ("E0029", "Desktop"): "Search results collapse customer fields to single letters and extend past the panel.",
    ("E0029", "Tablet"): "Product title, available quantity and unit price run together.",
    ("E0029", "Mobile"): "Product title and stock run together. Check scrolling past the fixed navigation.",
    ("E0030", "Desktop"): "Priced line extends past the panel. Total and field labels render vertically.",
    ("E0030", "Tablet"): "Remove item text extends beyond its button edge.",
    ("E0030", "Mobile"): "Fixed navigation crosses line inputs in the full-page capture. Check keyboard access.",
    ("B0058", "Tablet"): "Order options overlap the navigation rail. Check menu placement when scrolled.",
    ("F0023", "Mobile"): "Portal loading state shows only the header without a progress indicator.",
    ("B0196", "Mobile"): "Receipt retry instructions conflict with the unconfirmed repair intake notice.",
}
RECEIPT_WARNING_ON_LOAD = {
    "E0026", "30014", "F0006", "F0010", "F0012", "F0014", "F0016", "F0018", "F0020", "F0024",
}


def triage(step_id, device, area, height):
    if (step_id, device) in FULL_SIZE_NOTES:
        return "full size", FULL_SIZE_NOTES[step_id, device]
    if device == "Mobile" and step_id in RECEIPT_WARNING_ON_LOAD:
        return "full size", "Failed read incorrectly warns of a possibly posted receipt."
    if step_id == "S0005":
        return "full size", "Empty search asks customers to import a seller file that the portal cannot accept."
    if step_id == "10122":
        return "contact sheet", "Invitation accepted. The resulting view is Home."
    if area == "access":
        return "contact sheet", "Minimal sample. Production document layout and printing remain untested."
    if area == "putaway":
        return "contact sheet", "Developer preview. Posting and persistence require separate evidence."
    if area in {"catalog", "orders"} and height > 7000:
        return "contact sheet", "Long list. Check pagination, focus return and action access at full size."
    return "contact sheet", ""


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(name):
    with (ARCHIVE / name).open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def verify_archive():
    manifest = ARCHIVE / "SHA256SUMS.txt"
    if digest(manifest) != MANIFEST_SHA256:
        raise ValueError("Expected the SmartStock English archive for revision 0237cfc")
    hashes = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        if digest(ARCHIVE / name) != expected:
            raise ValueError(f"SHA-256 mismatch in {name}")
        hashes[name] = expected
    return hashes


def route(area, action):
    if area == "access":
        return "/api/method/smartstock.api.v1." + PRINT_METHOD[action]
    if area == "portal":
        return "/smartstock/#/customer-portal"
    if area == "putaway":
        return "/smartstock/putaway-demo.html"
    if area == "signin":
        return "/smartstock/#/invite/<token>" if "invitation" in action.lower() else "/smartstock/"
    return f"/smartstock/#/<company-id>/{area}"


def draw_step(sheet, index, step, images):
    x, y = (index % 4) * 436, (index // 4) * 212
    draw = ImageDraw.Draw(sheet)
    draw.text((x + 4, y + 2), f"{step['ID']}  {step['Screen']}", fill="white")
    for image, left, width in zip(images, (4, 199, 334), (190, 130, 97), strict=True):
        image.thumbnail((width, 190))
        sheet.paste(image, (x + left, y + 18))


def audit(sheets):
    hashes = verify_archive()
    steps = read_rows("screen-index.csv")
    notes = read_rows("layout-notes.csv")
    by_path = {note["Full page image"]: note for note in notes}
    if len(steps) != 721 or len({s["ID"] for s in steps}) != 721:
        raise ValueError("Incomplete or ambiguous capture IDs")
    if len(by_path) != len(notes):
        raise ValueError("Ambiguous layout notes")
    paths = {step[device] for step in steps for device in DEVICES}
    if len(paths) != 2163 or paths != {name for name in hashes if name.endswith(".jpg")}:
        raise ValueError("Incomplete or ambiguous JPEG coverage")
    results = []
    first_image = {}
    if sheets:
        (OUTPUT / "sheets").mkdir(exist_ok=True)
    for number, step in enumerate(steps):
        step_id, action = step["ID"], step["State or action"]
        area = step["PRD section"].split("#")[1]
        sheet_id, index = divmod(number, 32)
        if sheets and index == 0:
            sheet = Image.new("RGB", (1744, 1696), "#1d2731")
        images = []
        for device, (width, height) in DEVICES.items():
            name = step[device]
            if name != f"screens/{area}/{step_id}-{device.lower()}.jpg":
                raise ValueError(f"Unexpected screen mapping {name}")
            with Image.open(ARCHIVE / name) as image:
                image.load()
                w, h = image.size
                if image.format != "JPEG" or w < width or h < height:
                    raise ValueError(f"Unexpected image dimensions or encoding in {name}")
                if sheets:
                    images.append(image.copy())
            extra = w - width
            note = by_path.pop(name, None)
            if extra:
                expected = [step_id, name, str(width), str(w), str(h)]
                if not note or list(note.values()) != expected:
                    raise ValueError(f"Width evidence disagrees with layout notes for {name}")
            elif note:
                raise ValueError(f"Layout note without overflow for {name}")
            checksum = hashes[name]
            first = first_image.setdefault(checksum, name)
            review, note = triage(step_id, device, area, h)
            results.append({
                "id": step_id,
                "screen": step["Screen"],
                "action": action,
                "sample_access": step["Access"],
                "environment": step["Environment"],
                "prd": step["PRD section"],
                "route_or_method_template": route("home" if step_id == "10122" else area, action),
                "revision": "0237cfc",
                "locale": "en",
                "device": device,
                "viewport_width": width,
                "viewport_height": height,
                "image_width": w,
                "image_height": h,
                "overflow_px": extra,
                "width_check": "failed" if extra else "verified",
                "layout_finding": f"Page exceeds viewport by {extra}px" if extra else "",
                "visual_review_scale": review,
                "visual_review_note": note,
                "sheet": f"{sheet_id + 1:02}",
                "archive_path": name,
                "sha256": checksum,
                "identical_to": first if first != name else "",
                "interaction_check": "untested",
            })
        if sheets:
            draw_step(sheet, index, step, images)
            if index == 31 or number == len(steps) - 1:
                sheet.save(OUTPUT / "sheets" / f"{sheet_id + 1:02}.jpg", quality=91)
    if by_path:
        raise ValueError("Unmatched layout notes")
    MATRIX.parent.mkdir(parents=True, exist_ok=True)
    with MATRIX.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=results[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    print(f"Verified {len(hashes)} hashes, {len(steps)} steps and {len(results)} decoded images")
    print(f"Unique JPEGs by digest {len(first_image)}")
    print("Width failures", Counter(r["device"] for r in results if r["overflow_px"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheets", action="store_true", help="Build local visual contact sheets")
    audit(parser.parse_args().sheets)
