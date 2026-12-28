"""Remember why a visual search moved on, without promoting a screen to evidence."""
from datetime import datetime, timezone
import re
import unicodedata
from .m1_rules import digest


def matches_lock(table, candidate, specified):
    """Require the user's exact public identity, never the search query alone.

    A product title can support a candidate brand, not verify a parameter or
    override an identity which the page places on a different option.
    """
    if not specified:
        return True
    if not isinstance(specified, str) or not specified.strip() or len(specified)>48 or not candidate:
        return False
    def normalize(s):
        return " ".join(unicodedata.normalize("NFKC", s).casefold().split())
    term=normalize(specified)
    pattern=re.compile(r"(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9]|[-_.][a-z0-9])")
    def includes(s):
        return pattern.search(normalize(s)) is not None
    if includes(candidate["variant"]) or includes(candidate["heading"]):
        return True
    if any(includes(o) for o in table["options"] if o!=candidate["variant"]):
        return False
    if any(includes(s["heading"]) for s in table["sections"] if s["heading"]!=candidate["heading"]):
        return False
    return includes(candidate["product"])


def _keys(candidate):
    product = digest(candidate["link"])
    option = digest([product, candidate["variant"]])
    return product, option, digest([option, candidate["quotes"]])


class Screening:
    """One row only. No page text, price, link or private selector goes into feedback."""

    def __init__(self, requirements):
        self.requirements = tuple(requirements)
        self.skipped = {}
        self.prompted = set()
        self.clicks = {}
        self.last_click = None

    def _labels(self, labels):
        return list(dict.fromkeys(s for s in self.requirements if s in labels))[:8]

    def resume(self, visual):
        if (not visual or visual.get("retained") is not True or visual.get("status") != "candidate"
                or visual.get("retry_allowed") is False or visual["review"]["status"] != "mismatch"):
            return
        from .m2_visual_catalog import scoped_checks
        review = visual["review"]
        failed = [c for c in review["checks"] if c.get("hard") is True and c["status"] == "fail"]
        failed.extend(scoped_checks(review, "fail"))
        self.remember(visual, [c["label"] for c in failed], until=datetime.fromisoformat(visual["expires_at"]))

    def remember(self, candidate, conflicts, *, until=None):
        labels = self._labels(conflicts)
        if not labels:
            return
        product, option, section = _keys(candidate)
        self.skipped[section] = (product, option, labels, until)
        if self.last_click is not None:
            frame, x, y = self.last_click
            self.clicks[section] = (frame, x, y)

    def _active(self):
        now = datetime.now(timezone.utc)
        return {k: v for k, v in self.skipped.items() if not v[-1] or v[-1] > now}

    def feedback(self, candidate, fingerprint):
        active = self._active()
        if not active:
            return
        messages = list(active.values())
        fields = dict(count=len(active), conflicts=self._labels({s for _, _, labels, _ in messages for s in labels}))
        if candidate:
            product, _, key = _keys(candidate)
            fields.update(same_section=key in active,
                          same_product=any(p == product for p, *_ in messages))
        locations = [dict(x=x, y=y) for k, (frame,x,y) in self.clicks.items()
                     if frame == fingerprint and k in active]
        if locations:
            fields["prior_clicks_on_identical_frame"] = locations[-4:]
        return fields

    def reconsider(self, candidate, hint, remaining):
        """Ask the model for a fresh decision. Never select a different item here."""
        product, _, key = _keys(candidate)
        again = key in self._active()
        labels = hint.get("conflicts", []) if hint else []
        if not (again or labels):
            return
        sibling = hint and hint.get("alternatives")
        # Preserve a negative read when the host has no time to try another
        # option or only the same conflicting item is available.
        if remaining < (2 if sibling else 3) or product in self.prompted or len(self.prompted) >= 3:
            return
        self.prompted.add(product)
        self.remember(candidate, labels)
        return "repeat_conflict" if again else "reconsider_variant" if sibling else "reconsider_product"

    def summary(self, retained):
        """Only explanatory process notes may accompany the final confirmed receipt."""
        product, option, _ = _keys(retained)
        notes = []
        for prior, previous_option, labels, _ in self._active().values():
            if previous_option != option:
                note = dict(different_product=prior != product, conflicts=labels)
                if note not in notes:
                    notes.append(note)
        return notes[-4:]
