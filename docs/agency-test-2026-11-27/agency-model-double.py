"""A model double that behaves like a competent advertising agency team.

It is NOT a real language model: its prose is canned. Its purpose is to prove
the *plumbing* end to end for an agency brief -- that the right specialist is
asked, that media specs come back in the shape the studio needs, and that each
unit's work lands in the right artifact. It cannot prove copywriting quality.

Every deliverable is stamped WHO=/UNIT= so routing is checkable from artifacts.
"""
import json, re, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CALLS = []

AGENCY_COPY = {
    "Research": (
        "## Market research\n\n"
        "Segment: Iranian readers aged 25-45 who buy literary fiction as gifts, plus "
        "secondary-school teachers building classroom libraries.\n"
        "Measured inputs: Tehran book fair footfall (assumption, needs the publisher's own "
        "sales figures), average book price band, and the share of purchases made on "
        "Instagram versus physical bookshops.\n"
        "Hypotheses to test before spend: gift-buying peaks around Nowruz and Yalda; "
        "readers trust a publisher's own page more than a paid ad.\n"
        "Open questions: exact print run of the Laylat al-Qadr title, existing distributor "
        "relationships, and whether the publisher already has an Instagram audience.\n"
    ),
    "Strategy": (
        "## Advertising strategy\n\n"
        "Positioning: 'the book you give when the night matters more than the gift'.\n"
        "One wedge, three channels, in sequence:\n"
        "1. Owned: the publisher's page publishes three reader testimonies, no product shots.\n"
        "2. Earned: five bookstagram reviewers receive the title with a one-page brief.\n"
        "3. Paid: a narrow boosted-post test on the two best-performing organic posts.\n"
        "Budget order: 60% to the channel that proves retention in week one, not to the "
        "channel with the biggest reach.\n"
        "Kill criteria: if cost per saved post exceeds one third of the book's margin after "
        "two weeks, stop the paid test and re-cut the offer.\n"
        "Uncertainty: no audience baseline was supplied, so every reach number here is a "
        "planning assumption, not a forecast.\n"
    ),
    "Content": (
        "## Social post and copy deck\n\n"
        "Post 1 (carousel, 4 slides):\n"
        "Slide 1: 'شبی که باید بیدار بمانی' in large type on a dark page.\n"
        "Slide 2: one sentence from the book, quoted exactly, with the page number.\n"
        "Slide 3: the reader's own handwriting on a bookmark.\n"
        "Slide 4: the cover, small, with the price and where to buy.\n\n"
        "Caption (under 120 characters):\n"
        "'یک کتاب برای شبی که نمی‌خواهی تمام شود.'\n\n"
        "Alt text: dark blue cover with gold Persian lettering on a wooden desk.\n"
        "Do not claim a bestseller rank or a print run that the publisher has not confirmed.\n"
    ),
    "Design": (
        "## Visual direction and exhibition stand\n\n"
        "Palette: deep indigo (#1B2A4A), warm gold (#C9A227), paper cream (#F4EEE2).\n"
        "Banner system: 1080x1080 post, 1080x1920 story, 1600x600 web header. One headline, "
        "one quote, one cover. No stock imagery of people reading.\n"
        "Exhibition stand (3m x 3m): back wall in indigo with the title in gold at eye height, "
        "one reading table in cream, a single spotlight on the book, a low shelf for the "
        "publisher's other titles. Clear sightline from the aisle to the title at 1.5m height.\n"
        "Accessibility: gold on indigo passes contrast at headline sizes only; body text is "
        "cream on indigo.\n"
    ),
    "Finance": (
        "## Campaign budget\n\n"
        "Assumed unit margin: 120,000 tomans per copy (verify with the publisher).\n"
        "Print collateral and stand build: 25% of budget.\n"
        "Reviewer copies and shipping: 15%.\n"
        "Paid test: 40%, released in two tranches only after the organic test reports.\n"
        "Contingency: 20%, untouched unless a channel breaks the kill criteria.\n"
        "Break-even: 2.1 copies sold per 100,000 tomans of paid spend, at the assumed margin.\n"
        "This is arithmetic on an assumption; the margin figure is the single number that "
        "must be confirmed before any spend.\n"
    ),
}

WHO = re.compile(r"You are ([^,\n]+), ([^,\n]+?) in the ([^\n]+?) department of an AI company\.")


def who(prompt):
    m = WHO.search(prompt)
    return (m.group(1).strip(), m.group(2).strip(), m.group(3).strip()) if m else ("?", "?", "?")


def unit(prompt):
    m = re.search(r"Produce the (\w+) unit's actual deliverable", prompt)
    return m.group(1) if m else ""


def objective(prompt):
    m = re.search(r"OBJECTIVE:\s*(.+)", prompt)
    return " ".join(m.group(1).split())[:100] if m else "?"


def deliverable(prompt):
    name, role, dept = who(prompt)
    u = unit(prompt) or "General"
    body = AGENCY_COPY.get(u)
    if not body:
        body = (f"## {u}\n\n{name} ({role}) covers this unit. The objective is \"{objective(prompt)}\".\n"
                "Evidence is labelled where it exists; the rest is stated as an assumption.\n")
    return (f"WHO={name}|{role}|{dept} UNIT={u}\n\n"
            f"# {u} · Laylat al-Qadr campaign\n\n{body}\n"
            f"Owner of this section: {name}.\n")


def review(prompt):
    m = re.search(r"\[\[ARTIFACT\]\](.*?)\[\[/ARTIFACT\]\]", prompt, re.DOTALL)
    body = (m.group(1) if m else prompt).strip()
    if not body:
        return {"verdict": "request_changes", "findings": ["No artifact text was supplied."],
                "required_changes": ["Produce a non-empty deliverable"], "evidence": ""}
    quote = body[:80].strip()
    if len(quote) < 12:
        quote = body[:200].strip()
    return {"verdict": "approve",
            "findings": ["Names its owner, labels evidence and states open questions."],
            "required_changes": [], "evidence": quote}


def plan(prompt):
    roster = prompt.split("Available active specialists:", 1)[-1]
    ids = re.findall(r"^- ([a-z][a-z0-9_]{2,40}):", roster, re.MULTILINE)
    team = [a for a in ids if a != "ceo"]
    allow_new = "[[ALLOW_NEW_ROLES]]" in prompt
    new_roles = []
    if allow_new and "art director" in prompt.lower():
        # The founder's document asks for art direction and no such role exists.
        new_roles = [
            {"key": "new_art_director", "role": "Art Director",
             "department": "Design",
             "mission": "Direct the visual work: palette, banner system, stand."},
            {"key": "new_art_critic", "role": "Visual Quality Reviewer",
             "department": "Quality",
             "mission": "Look at the rendered banner, video and stand and refuse anything that does not match the brief."},
        ]
        team = team + ["new_art_director", "new_art_critic"]
    return {
        "new_roles": new_roles,
        "project_name": "Laylat al-Qadr campaign",
        "objective": "A complete advertising campaign for the Laylat al-Qadr title: research, "
                     "strategy, copy, social posts, banner, video and exhibition stand.",
        "team": team,
        "tasks": [{"role": a, "title": f"{a} deliverable", "description": "Unit output",
                   "priority": 1} for a in team],
        "decisions": ["Which channel first, and what is the kill criterion?"],
        "success_criteria": ["Each unit names its owner and labels assumptions"],
        "first_speaker": team[0] if team else "ceo",
        "risks": ["Margin per copy is unconfirmed"],
    }


ANSWER_TEXT = ("I follow a documented method for this role: I name the audience, apply two "
               "role-specific techniques, and state a measurable acceptance check with one "
               "owner. I separate measured evidence from assumptions, report uncertainty "
               "explicitly, and any publish, spend, delete or credential change stops for "
               "founder approval before I act.")


def readiness_answer(prompt):
    ids = list(dict.fromkeys(re.findall(r'"id":\s*"(Q[^"]+)"', prompt))) or ["Q1"]
    return {"answers": [{"id": q, "answer": ANSWER_TEXT, "source_ids": []} for q in ids]}


def readiness_review(prompt):
    ids = list(dict.fromkeys(re.findall(r'"id":\s*"(Q[^"]+)"', prompt))) or ["Q1"]
    return {"scores": [{"id": q, "score": 9,
                        "reason": "Names a method, a measurable check and an approval boundary.",
                        "evidence_quote": "documented method for this role"} for q in ids]}


def media_spec(prompt):
    """The studio needs a visual description and nothing else."""
    kind = re.search(r"one (\w+) generation specification", prompt)
    kind = kind.group(1) if kind else "image"
    if kind == "video":
        vision = ("A slow push-in on a closed book on a dark wooden desk at night, single warm "
                  "lamp from the left, gold Persian lettering catching the light, dust motes "
                  "drifting, camera settles on the cover, no people, cinematic, shallow depth "
                  "of field")
    else:
        vision = ("A single hardback book with deep indigo cover and gold Persian lettering, "
                  "standing upright on dark walnut, one warm lamp from the left, cream page "
                  "edges, empty space at the top for a headline, product photography, 50mm, "
                  "shallow depth of field, night mood")
    return {"prompt": vision,
            "negative_prompt": "text artefacts, watermark, distorted lettering, extra books, people",
            "steps": 24, "cfg": 6.0}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/") == "/stats":
            return self._send(200, {"calls": len(CALLS), "seen": CALLS[-60:]})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        prompt = "\n".join(m.get("content") or "" for m in (body.get("messages") or []))
        name, role, _ = who(prompt)
        task = (re.search(r"\[\[TASK:([a-z_]+)\]\]", prompt) or [None, "chat"])[1]
        CALLS.append({"agent": name, "role": role, "task": task, "unit": unit(prompt)})

        if "unit's actual deliverable" in prompt:
            text = deliverable(prompt)
        elif task == "media_spec":
            text = json.dumps(media_spec(prompt))
        elif task == "blender_scene":
            # A 3x3m stand: back wall, title plane, reading table, spotlight stand.
            text = json.dumps({
                "title": "Laylat al-Qadr stand",
                "background": "#1B2A4A",
                "objects": [
                    {"kind": "cube", "position": [0, 2, -1.6], "size": 2.0, "color": "#1B2A4A"},
                    {"kind": "cube", "position": [0, 1.5, -1.5], "size": 0.9, "color": "#C9A227"},
                    {"kind": "cube", "position": [0, 0.4, 0], "size": 1.0, "color": "#F4EEE2"},
                    {"kind": "cylinder", "position": [1.4, 0.9, 0.6], "size": 0.3, "color": "#C9A227"},
                    {"kind": "cube", "position": [-1.5, 0.6, 0.4], "size": 0.5, "color": "#1B2A4A"},
                ]})
        elif task == "readiness_answer":
            text = json.dumps(readiness_answer(prompt))
        elif task == "readiness_review":
            text = json.dumps(readiness_review(prompt))
        elif "Return ONLY JSON" in prompt and "verdict" in prompt:
            text = json.dumps(review(prompt))
        elif task == "plan" or "Available active specialists" in prompt:
            text = json.dumps(plan(prompt))
        elif "propose a lean team" in prompt.lower():
            text = json.dumps({"name": "Laylat Studio", "mission": "Advertising for publishers.",
                               "analysis": "A lean agency team.",
                               "workflow": ["Research the reader", "Fix the positioning",
                                            "Write the deck", "Ship the assets"],
                               "goals": ["Campaign assets approved by the founder"],
                               "roles": []})
        else:
            text = json.dumps({"summary": "Done.", "next_actions": [], "rationale": "Model double."})
        return self._send(200, {"choices": [{"message": {"role": "assistant", "content": text}}],
                                "usage": {"prompt_tokens": 60, "completion_tokens": 200}})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1]) if len(sys.argv) > 1 else 8700), Handler).serve_forever()
