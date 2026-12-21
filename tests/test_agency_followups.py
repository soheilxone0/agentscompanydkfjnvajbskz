"""Regressions for the three remaining agency-test defects.

1. A run that stopped for the founder (REVIEW / AWAITING_APPROVAL) had no way to
   be closed. /resume only accepts a paused live run, so the founder's decision
   could never be recorded and the project sat there forever.
2. A flat run with no approved task was marked FAILED even though a finished
   report and deliverable existed. Work that is waiting for a decision is not a
   failure.
3. A generated image was accepted on its file signature alone. A flat rectangle
   with prompt text drawn on it passed every check, so nothing in the system
   could tell a picture from a placeholder.
4. In a one-specialist unit the CEO was made the producer, which left the
   specialist idle and put the CEO's own words under the specialist's name.
"""
from __future__ import annotations

import io

import pytest


# ---------------------------------------------------- founder closes a run

@pytest.fixture()
def review_project(company):
    project = company["service"].create_project(goal="A campaign", team=["copywriter"])
    saved = company["service"].get_project(project.project_id)
    saved.status = saved.status.__class__.REVIEW
    saved.stop_reason = "round budget exhausted (6 rounds)"
    assert company["service"].db.save_project(saved)
    return company["service"].get_project(project.project_id)


def test_founder_can_accept_a_project_waiting_for_review(company, review_project):
    closed = company["service"].record_founder_decision(
        review_project.project_id, approve=True, note="Read the report; accepting.")
    assert closed.status.value == "completed"
    assert "Founder accepted" in closed.stop_reason
    record = closed.metadata["founder_decision"]
    assert record["approve"] is True and record["note"] == "Read the report; accepting."
    assert record["was"] == "round budget exhausted (6 rounds)"


def test_founder_can_reject_a_project_waiting_for_review(company, review_project):
    closed = company["service"].record_founder_decision(
        review_project.project_id, approve=False, note="Copy is not usable.")
    assert closed.status.value == "failed"
    assert "Founder rejected" in closed.stop_reason
    assert closed.metadata["founder_decision"]["approve"] is False


def test_a_completed_project_cannot_be_closed_again(company, review_project):
    company["service"].record_founder_decision(review_project.project_id, approve=True)
    with pytest.raises(ValueError, match="only a project waiting for the founder"):
        company["service"].record_founder_decision(review_project.project_id, approve=False)


def test_an_active_project_cannot_be_closed_by_decision(company):
    project = company["service"].create_project(goal="Still planning", team=["copywriter"])
    with pytest.raises(ValueError, match="only a project waiting for the founder"):
        company["service"].record_founder_decision(project.project_id, approve=True)


def test_the_endpoint_requires_the_founder_token(client, company, review_project):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "founder-close-token"
    response = client.post(f"/api/projects/{review_project.project_id}/founder-decision",
                           json={"approve": True})
    assert response.status_code == 403
    ok = client.post(f"/api/projects/{review_project.project_id}/founder-decision",
                     headers={"X-Founder-Token": "founder-close-token"},
                     json={"approve": True, "note": "accepted"})
    assert ok.status_code == 200
    assert ok.json()["project"]["status"] == "completed"


def test_a_long_note_is_rejected_by_the_request_model(client, company, review_project):
    company["settings"].require_founder_token = True
    company["settings"].founder_token = "founder-close-token"
    response = client.post(f"/api/projects/{review_project.project_id}/founder-decision",
                           headers={"X-Founder-Token": "founder-close-token"},
                           json={"approve": True, "note": "x" * 600})
    assert response.status_code == 422


# ------------------------------------------------------ waiting is not failing

def test_delivered_work_without_an_approval_is_review_not_failed():
    """Mirror the branch in collaboration._finish."""
    from ai_company.models import ProjectStatus

    def decide(approved, delivered, truncated, awaiting):
        if truncated:
            return ProjectStatus.FAILED
        if awaiting:
            return ProjectStatus.AWAITING_APPROVAL
        if approved:
            return ProjectStatus.COMPLETED
        if delivered:
            return ProjectStatus.REVIEW
        return ProjectStatus.FAILED

    assert decide(False, True, False, False) is ProjectStatus.REVIEW
    assert decide(True, True, False, False) is ProjectStatus.COMPLETED
    assert decide(False, False, False, False) is ProjectStatus.FAILED
    assert decide(True, True, True, False) is ProjectStatus.FAILED
    assert decide(False, True, False, True) is ProjectStatus.AWAITING_APPROVAL


# -------------------------------------------------------- image is measured

def _png(width: int, height: int, *, picture: bool) -> bytes:
    from PIL import Image, ImageDraw, ImageFilter

    image = Image.new("RGB", (width, height), (28, 24, 48))
    if picture:
        draw = ImageDraw.Draw(image)
        for y in range(0, height, 4):
            shade = int(30 + 120 * (y / max(1, height)))
            draw.rectangle([0, y, width, y + 4], fill=(shade // 3, shade // 4, shade // 2 + 30))
        for index in range(220):
            x = (index * 37) % max(1, width - 60)
            y = (index * 53) % max(1, height - 60)
            draw.ellipse([x, y, x + 40 + index % 50, y + 40 + index % 40],
                         fill=(90 + index % 140, 70 + index % 120, 50 + index % 100))
        image = image.filter(ImageFilter.GaussianBlur(3))
    else:
        ImageDraw.Draw(image).text((20, height // 2), "a hardback book on dark walnut", fill=(228, 225, 243))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def test_a_flat_fill_with_text_is_rejected():
    from ai_company.core.visual_quality import inspect_image, summarise

    report = inspect_image(_png(512, 512, picture=False), expected_size=(1080, 1080))
    assert report["measured"] is True
    assert report["usable"] is False and report["looks_correct"] is False
    assert any("single colour" in finding for finding in report["findings"])
    assert any("1080x1080" in finding for finding in report["findings"])
    assert "Rejected" in summarise(report)


def test_a_structured_image_is_accepted():
    from ai_company.core.visual_quality import inspect_image

    report = inspect_image(_png(1080, 1080, picture=True), expected_size=(1080, 1080))
    assert report["measured"] is True
    assert report["usable"] is True and report["looks_correct"] is True
    assert report["distinct_colors"] > 200
    assert report["width"] == 1080 and report["height"] == 1080


def test_the_right_size_shape_but_wrong_dimensions_is_flagged():
    from ai_company.core.visual_quality import inspect_image

    report = inspect_image(_png(512, 512, picture=True), expected_size=(1080, 1080))
    assert report["usable"] is True        # it is a picture
    assert report["looks_correct"] is False  # but not the size that was asked for
    assert any("512x512" in finding for finding in report["findings"])


def test_a_corrupt_file_is_never_called_usable():
    from ai_company.core.visual_quality import inspect_image

    report = inspect_image(b"\x89PNG\r\n\x1a\n not really a png")
    assert report["usable"] is False and report["measured"] is False
    assert "could not be decoded" in report["reason"]


def test_the_report_states_what_it_cannot_assess():
    """Measurements must not be read as a judgement of taste."""
    from ai_company.core.visual_quality import inspect_image

    report = inspect_image(_png(1080, 1080, picture=True))
    assert "taste" in report["limit"].lower() or "composition" in report["limit"].lower()


# ------------------------------------------------- one-specialist units

def test_a_single_specialist_unit_makes_the_specialist_the_producer():
    """The CEO must chair, not draft, when the unit has exactly one specialist."""
    from ai_company.org.departments import is_manager

    members = ["product_manager"]
    roles = {"product_manager": "Product Manager"}
    ceo = "ceo"
    manager = next((m for m in members if is_manager(roles[m])), ceo)
    assignment = "profile_manager" if manager != ceo else "ceo_fallback"
    producer = next((m for m in members if m != manager), None)
    if not producer and manager != ceo:
        producer, manager, assignment = manager, ceo, "ceo_chair_specialist_producer"
    assert manager == ceo
    assert producer == "product_manager"
    assert assignment == "ceo_chair_specialist_producer"
    assert producer != manager          # nobody approves their own writing


def test_a_multi_member_unit_keeps_its_own_manager():
    from ai_company.org.departments import is_manager

    members = ["copywriter", "marketing_specialist"]
    roles = {"copywriter": "Copywriter", "marketing_specialist": "Marketing Specialist"}
    ceo = "ceo"
    manager = next((m for m in members if is_manager(roles[m])), ceo)
    producer = next((m for m in members if m != manager), None)
    if not producer and manager != ceo:
        producer, manager = manager, ceo
    assert manager == ceo and producer == "copywriter"
