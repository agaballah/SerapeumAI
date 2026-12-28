"""Stable routes and bilingual copy for the desktop workspace."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    key: str
    label: str
    title: tuple[str, str]
    guide: tuple[str, str]


ROUTES = (
    Route("dashboard", "Dashboard", ("Project desk", "مساحة المشروع"),
          ("Start here, then follow the sources through to review.", "ابدأ هنا وتابع المصادر لحد المراجعة.")),
    Route("documents", "Documents", ("Files & references", "الملفات والمراجع"),
          ("Check the original, the revision and the selected reference edition.", "راجع الملف الأصلي والإصدار وطبعة المرجع المختارة.")),
    Route("chat", "Expert Chat", ("Ask & review", "اسأل وراجع"),
          ("Read the sources and assumptions before you decide.", "راجع المصادر والافتراضات قبل القرار.")),
    Route("facts", "Facts", ("Evidence register", "سجل الأدلة"),
          ("Inspect source locations and review status.", "افحص مواضع الأدلة وحالة المراجعة.")),
    Route("schedule", "Schedule", ("Programme review", "مراجعة البرنامج الزمني"),
          ("Inspect native dates and relationships; unknowns stay unknown.", "راجع التواريخ والعلاقات من الملف؛ المجهول يظل مجهولاً.")),
    Route("truth_map", "Truth Map", ("Linked evidence", "الأدلة المترابطة"),
          ("Follow relationships without changing the originals.", "تتبّع العلاقات من غير تعديل الأصول.")),
    Route("explorer", "Database Inspector", ("Local records", "السجلات المحلية"),
          ("Inspect the saved project records.", "افحص سجلات المشروع المحفوظة.")),
)

BY_KEY = {route.key: route for route in ROUTES}
KEY_ROUTES = dict(zip("123456", (r.key for r in ROUTES[:6])))


def shell_copy(key, arabic, project=None):
    route = BY_KEY[key]
    lang = int(bool(arabic))
    if project:
        name = " ".join(str(project).split())
        project_caption = name[:42] + ("…" if len(name) > 42 else "")
    else:
        project_caption = ("No active project", "لا يوجد مشروع مفتوح")[lang]
    return route.title[lang], route.guide[lang], project_caption

def managed_assistant_caption(ready, reason, arabic=False):
    """Small user-facing runtime status, without exposing model controls."""
    lang=int(bool(arabic))
    if ready:
        return ("Local assistant ready", "المساعد المحلي جاهز")[lang]
    if any(word in str(reason or "").casefold() for word in ("on standby","paused for protected source")):
        return ("Local assistant on standby — starts when needed", "المساعد المحلي في الانتظار")[lang]
    if "not enough available ram" in str(reason or "").casefold():
        return ("Review mode: free RAM and restart", "وضع المراجعة: حرّر الذاكرة وأعد التشغيل")[lang]
    return ("Review mode: see Inspector", "وضع المراجعة: راجع الفاحص")[lang]


def inspector_bounds(client_width, client_height, toolbar_bottom, scale=1.0):
    """Fit the drawer to the window client area, independent of page grid requests."""
    margin = max(4, round(10 * scale))
    top = min(max(margin, toolbar_bottom + margin), max(margin, client_height - 2 * margin))
    width = max(1, min(round(300 * scale), client_width - 2 * margin))
    height = max(1, min(round(264 * scale), client_height - top - margin))
    return max(0, client_width - width - margin), top, width, height
