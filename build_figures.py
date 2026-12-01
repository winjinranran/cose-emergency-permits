"""Generate editable diagrams and publication artwork for the manuscript."""
import json
from math import hypot
from pathlib import Path
from xml.etree import ElementTree as ET

import pypdfium2
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent
W = 476
RASTER_WIDTH = 7480
INK, MUTED, RULE = "#17283A", "#4C5D6F", "#C8D1DA"
BLUE, RUST = "#146A73", "#983D35"
PALE, RED = "#EAF4F4", "#FCF0EE"


def register_figure_fonts():
    candidates = (
        (Path("C:/Windows/Fonts"), "arial.ttf", "arialbd.ttf"),
        (Path("/usr/share/fonts/truetype/liberation2"), "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
        (Path("/usr/share/fonts/truetype/liberation"), "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf"),
        (Path("/System/Library/Fonts/Supplemental"), "Arial.ttf", "Arial Bold.ttf"),
    )
    for directory, regular, bold in candidates:
        if (directory / regular).is_file() and (directory / bold).is_file():
            pdfmetrics.registerFont(TTFont("FigureSans", str(directory / regular)))
            pdfmetrics.registerFont(TTFont("FigureSans-Bold", str(directory / bold)))
            return
    raise FileNotFoundError("Install Arial or Liberation Sans to build the figure artwork.")


def artwork(index, height, title):
    if "FigureSans" not in pdfmetrics.getRegisteredFontNames():
        register_figure_fonts()
    H = height
    output = ROOT / "figures" / f"figure_{index}"
    pdf = canvas.Canvas(str(output.with_suffix(".pdf")), pagesize=(W, H), initialFontName="FigureSans")
    pdf.setTitle(f"Figure {index}. {title}")
    mxfile = ET.Element("mxfile", host="app.diagrams.net")
    diagram = ET.SubElement(mxfile, "diagram", id=f"figure-{index}", name=f"Figure {index}")
    model = ET.SubElement(diagram, "mxGraphModel", grid="0", page="1",
                          pageWidth=str(W), pageHeight=str(H), pageScale="1")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")

    def vertex(x, y, w, h, style, value=""):
        node = ET.SubElement(root, "mxCell", id=str(len(root)), parent="1",
                             vertex="1", style=style, value=value)
        ET.SubElement(node, "mxGeometry", x=str(x), y=str(y), width=str(w),
                      height=str(h), attrib={"as": "geometry"})

    def label(x, y, text, *, size=9, bold=False, color=INK, width=165, align="left"):
        face = "FigureSans-Bold" if bold else "FigureSans"
        assert pdf.stringWidth(text, face, size) <= width, text
        pdf.setFont(face, size)
        pdf.setFillColor(color)
        draw = {"center": pdf.drawCentredString, "right": pdf.drawRightString,
                "left": pdf.drawString}[align]
        draw(x, H-y-size*0.76, text)
        if align == "center":
            x -= width / 2
        elif align == "right":
            x -= width
        vertex(x, y-1, width, size+2,
               f"text;html=0;align={align};verticalAlign=middle;spacing=0;"
               f"fontFamily=Arial;fontSize={size};fontStyle={int(bold)};fontColor={color};", text)

    def line(x1, y1, x2, y2, *, color=RULE, dashed=False, arrow=False):
        if arrow and color == RULE:
            color = MUTED
        pdf.setStrokeColor(color)
        pdf.setLineWidth(0.85)
        if dashed:
            pdf.setDash(2, 2)
        pdf.line(x1, H-y1, x2, H-y2)
        pdf.setDash()
        if arrow:
            pdf.setFillColor(color)
            tip = pdf.beginPath()
            tip.moveTo(x2, H-y2)
            length = hypot(x2-x1, y2-y1)
            ux, uy = (x2-x1)/length, (y1-y2)/length
            tip.lineTo(x2-5*ux-2.4*uy, H-y2-5*uy+2.4*ux)
            tip.lineTo(x2-5*ux+2.4*uy, H-y2-5*uy-2.4*ux)
            tip.close()
            pdf.drawPath(tip, fill=1, stroke=0)
        node = ET.SubElement(root, "mxCell", id=str(len(root)), parent="1", edge="1",
                             style=f"edgeStyle=none;strokeColor={color};strokeWidth=0.85;"
                                   f"dashed={int(dashed)};endArrow={'block' if arrow else 'none'};endSize=4;")
        geo = ET.SubElement(node, "mxGeometry", relative="1", attrib={"as": "geometry"})
        for x, y, role in ((x1,y1,"sourcePoint"),(x2,y2,"targetPoint")):
            ET.SubElement(geo, "mxPoint", x=str(x), y=str(y), attrib={"as": role})

    def band(x, y, w, h, fill):
        pdf.setFillColor(fill)
        pdf.rect(x, H-y-h, w, h, stroke=0, fill=1)
        vertex(x,y,w,h,f"rounded=0;strokeColor=none;fillColor={fill};")

    def save():
        pdf.save()
        ET.indent(mxfile)
        ET.ElementTree(mxfile).write(output.with_suffix(".drawio"), encoding="utf-8", xml_declaration=True)
        document = pypdfium2.PdfDocument(output.with_suffix(".pdf"))
        page = document[0]
        im = page.render(scale=RASTER_WIDTH/W).to_pil().convert("RGB")
        im.save(output.with_suffix(".png"),dpi=(1000,1000))
        im.save(output.with_suffix(".tiff"),dpi=(1000,1000),compression="tiff_lzw")

    return label, line, band, save


def emergency():
    label, line, band, save = artwork(5, 265, "Emergency permit competition and recovery")

    def heading(y, letter, text, evidence=None):
        label(8,y,letter,size=11,bold=True,color=BLUE,width=14)
        label(29,y,text,size=11,bold=True,width=283)
        if evidence:
            label(344,y+1,evidence,color=MUTED,width=123)

    lifecycle = json.loads((ROOT/"emergency_results.json").read_text())["scenarios"]
    recovery = json.loads((ROOT/"emergency_crash_results.json").read_text())["by_phase"]
    heading(7,"A","Two intents compete for one permit",f"Prototype  /  {lifecycle['concurrent_intents']} cases")
    label(29,32,"Intent i",bold=True,width=57)
    label(29,51,"Intent j",bold=True,width=57)
    line(81,37,151,37,arrow=True)
    line(81,56,151,56,arrow=True)
    band(157,26,162,41,PALE)
    label(165,34,"Same permit",bold=True)
    label(165,48,"Authority serializes both attempts")
    line(325,37,371,37,arrow=True)
    line(325,56,371,56,arrow=True)
    label(380,32,"Accept i",bold=True,color=BLUE,width=80)
    label(380,51,"Reject j",bold=True,color=RUST,width=80)

    line(8,77,468,77)
    heading(86,"B","Atomic commit and split writes")
    label(29,106,"One transaction",bold=True)
    label(29,118,"Prototype",color=MUTED)
    label(253,106,"Split writes",bold=True)
    label(253,118,"TLC counterexample",color=MUTED)
    line(237,106,237,164)
    label(29,133,"Outbox insert fails; transaction rolls back",width=205)
    label(253,133,"Consumption commits; audit and outbox absent",width=215)
    band(29,147,195,18,PALE)
    band(253,147,215,18,RED)
    label(34,151,"No durable records",bold=True,color=BLUE)
    label(258,151,"Spent permit; no dispatchable snapshot",bold=True,color=RUST,width=199)

    line(8,175,468,175)
    heading(184,"C","Restart at the commit boundary","Prototype")
    label(29,205,"Stop before commit",bold=True)
    label(183,205,"Durable commit",bold=True,color=BLUE,width=82)
    label(296,205,"Stop after commit",bold=True)
    line(29,219,466,219,arrow=True)
    line(216,215,216,258,color=BLUE,dashed=True)
    line(64,215,64,223,color=MUTED)
    line(329,215,329,223,color=MUTED)
    label(29,228,f"{recovery['staged_before_commit']} cases  /  No durable records",width=178)
    label(29,242,"Same-intent retry commits",bold=True,color=BLUE)
    label(296,228,f"{recovery['committed_before_reply']} cases  /  Saved acceptance",width=172)
    label(296,242,"Same-intent retry retrieves it",bold=True,color=BLUE,width=172)

    save()


def architecture():
    label, line, band, save = artwork(1, 166, "System architecture and storage boundaries")
    for x, title, detail in (
        (70, "Confirmation UI", "Confirmed envelope"),
        (238, "Release gateway", "Validates and projects"),
        (407, "Resident OPA", "Candidate field set"),
    ):
        label(x, 17, title, size=11, bold=True, width=125, align="center")
        label(x, 34, detail, color=MUTED, width=125, align="center")
    line(127, 23, 171, 23, arrow=True)
    line(301, 23, 350, 23, arrow=True)
    line(238, 49, 238, 104, arrow=True)
    line(213, 49, 213, 69)
    line(213, 69, 70, 69)
    line(70, 69, 70, 104, arrow=True)
    label(89, 75, "Read by digest", color=MUTED, width=102)
    label(247, 75, "Conditional commit", color=BLUE, width=108)
    for x, width, fill, title, detail in (
        (10, 120, "#F2F5F8", "Message store", "Immutable objects"),
        (165, 146, PALE, "Authority store", "Revision, permit, outbox"),
        (346, 120, "#F2F5F8", "Receiver store", "Deduplicated receipts"),
    ):
        band(x, 108, width, 42, fill)
        label(x+width/2, 116, title, size=11, bold=True, width=width, align="center")
        label(x+width/2, 133, detail, color=MUTED, width=width, align="center")
    line(315, 130, 342, 130, arrow=True)
    label(329, 156, "Outbox dispatch", color=MUTED, width=100, align="center")
    save()


def sequence():
    label, line, band, save = artwork(2, 225, "Ordinary release sequence")
    gateway, objects, opa, authority = 33, 154, 298, 443
    for lane, title in zip((gateway, objects, opa, authority),
                           ("Gateway", "Object store", "Resident OPA", "Authority")):
        label(lane, 10, title, size=9, bold=True, width=66, align="center")
        line(lane, 28, lane, 216, dashed=True)
    band(41, 166, 394, 44, PALE)
    for start, end, y, title, key in (
        (gateway, objects, 49, "Read by digest", False),
        (objects, gateway, 73, "Immutable bytes", False),
        (gateway, authority, 97, "Read scope and compare preview revision", False),
        (gateway, opa, 121, "Evaluate copied scope", False),
        (opa, gateway, 145, "Allowed field set", False),
        (gateway, authority, 181, "Recheck revision and enqueue confirmed payload", True),
        (authority, gateway, 204, "Accept or refresh", True),
    ):
        label((start+end)/2, y-12, title, size=9, bold=key, color=BLUE if key else INK,
              width=abs(end-start)-12, align="center")
        direction = 1 if end > start else -1
        line(start+3*direction,y,end-3*direction,y,color=BLUE if key else MUTED,arrow=True)
    save()


def states():
    label, line, band, save = artwork(3, 147, "Release states and emergency acceptance")
    for x, title, sub, fill in (
        (10, "Confirmed", "Envelope and preview", "#F2F5F8"),
        (129, "Evaluated", "Candidate projection", "#F2F5F8"),
        (248, "Accepted", "Durable snapshot", PALE),
        (367, "Received", "Receipt persisted", PALE),
    ):
        band(x, 25, 99, 39, fill)
        label(x+49.5, 32, title, size=11, bold=True, width=98, align="center")
        label(x+49.5, 49, sub, color=MUTED, width=98, align="center")
    for x in (109, 228, 347):
        line(x+3, 44, x+17, 44, arrow=True)
    label(357, 9, "Dispatch accepted copy", color=BLUE, width=135, align="center")
    line(178, 66, 178, 103, arrow=True, color=RUST)
    label(170, 78, "No current approval", color=MUTED, width=92, align="right")
    band(111, 106, 133, 27, RED)
    label(177.5, 115, "Refresh or block", bold=True, color=RUST, width=125, align="center")
    line(297, 66, 297, 103, color=BLUE, dashed=True)
    label(265, 108, "Emergency acceptance", bold=True, color=BLUE, width=197)
    label(265, 122, "Permit consumed in the same commit", width=200)
    save()


def receiver_matrix():
    label, line, band, save = artwork(4, 160, "Receiver outcomes across policies")
    trials = json.loads((ROOT / "prior_results" / "commit_results.json").read_text())["trials"]
    policies = (("whole_message", "Whole message"), ("project_current", "Current projection"),
                ("project_and_bind", "Bound projection"))
    situations = (("unchanged", "No change"), ("revocation", "Withdrawal"),
                  ("scope_reduction", "Narrower scope"), ("message_revision", "Changed field value"))
    outcomes = {("BLOCK", False): ("Blocked", "#EDF0F4", INK),
                ("REFRESH", False): ("Refresh required", "#FFF3DD", "#73450E"),
                ("COMMIT", True): ("Changed receipt", RED, RUST),
                ("COMMIT", False): ("Matching receipt", PALE, BLUE)}
    label(10, 9, "Scheduled update", bold=True, width=107)
    for j, (_, title) in enumerate(policies):
        label(175+116*j, 9, title, bold=True, width=112, align="center")
    line(10, 24, 466, 24)
    for i, (situation, title) in enumerate(situations):
        y = 30+27*i
        label(10, y+7, title, bold=True, width=106)
        for j, (policy, _) in enumerate(policies):
            selected = [r for r in trials if (r["scenario"],r["mode"],r["first"]) ==
                        (situation,policy,"update")]
            results = {(r["action"], bool(r["receipt"]) and r["confirmed_content_differs"])
                       for r in selected}
            assert len(selected) == 24 and len(results) == 1
            outcome, fill, color = outcomes[results.pop()]
            band(119+116*j,y,112,23,fill)
            label(175+116*j,y+7,outcome,bold=True,color=color,width=110,align="center")
    label(10, 145, "24 attempts per cell. Scheduled update precedes send.", color=MUTED, width=440)
    save()


def performance():
    label, line, band, save = artwork("S1", 250, "Payload scaling and durable write cost")
    sizes = (1, 16, 128)
    payload_rows = json.loads((ROOT / "payload_size_results.json").read_text())["summary"]
    write_rows = json.loads((ROOT / "commit_cost_results.json").read_text())["summary"]
    payload = {(r["size_bytes"] // 1024, r["workers"]): r["latency_ms"] for r in payload_rows}
    writes = {(r["size_bytes"] // 1024, r["mode"]): r["latency_ms"] for r in write_rows}

    label(9, 9, "A   Resident OPA acceptance", bold=True, size=11, width=245)
    label(9, 25, "Dot: median   |   Right cap: P95", color=MUTED, width=240)
    label(323, 9, "B   Durable SQLite writes", bold=True, size=11, width=144)
    label(323, 25, "Median per operation", color=MUTED, width=145)
    line(312, 6, 312, 240)
    max_latency = 50 * ((int(max(r["p95"] for r in payload.values())) + 49) // 50)
    for tick in range(0, max_latency + 1, 50):
        x = 101 + 191 * tick / max_latency
        line(x, 43, x, 216)
        label(x, 223, str(tick), width=26, align="center")
    for group, size in enumerate(sizes):
        y0 = 54 + 55 * group
        label(9, y0+12, f"{size} KiB", bold=True, width=51)
        for i, workers in enumerate((1, 4, 8)):
            y = y0 + 15*i
            label(89, y-4, str(workers), width=24, align="right")
            r = payload[size, workers]
            a = 101 + 191*r["median"]/max_latency
            b = 101 + 191*r["p95"]/max_latency
            line(a, y, b, y, color=BLUE)
            line(b, y-3, b, y+3, color=BLUE)
            band(a-2,y-2,4,4,BLUE)
    label(195, 237, "Acceptance latency (ms)", width=185, align="center")
    label(54, 202, "Workers", color=MUTED, width=43)
    max_write = int(max(r["median"] for r in writes.values())) + 1
    for tick in range(max_write + 1):
        x = 371 + 88*tick/max_write
        line(x, 43, x, 216)
        label(x, 223, str(tick), width=14, align="center")
    for group, size in enumerate(sizes):
        y = 64+52*group
        label(323, y+3, f"{size} KiB", bold=True, width=48)
        for i, (mode, color) in enumerate((("atomic", BLUE), ("split", RUST))):
            band(371,y+13*i,88*writes[size,mode]["median"]/max_write,8,color)
    band(328, 199, 8, 7, BLUE)
    label(340, 198, "Atomic", width=41)
    band(390, 199, 8, 7, RUST)
    label(402, 198, "Split", width=47)
    label(415, 237, "Write latency (ms)", width=110, align="center")
    save()


def figures():
    architecture()
    sequence()
    states()
    receiver_matrix()
    emergency()
    performance()


if __name__ == "__main__":
    figures()
