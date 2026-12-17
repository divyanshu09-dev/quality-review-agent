"""Auto-discovery template tag for Office add-in SSO popup bridges.

Each add-in package ships a ``templates/addin_sso_popup_complete.html``
inside its own folder. The ``{% addin_sso_bridges %}`` tag walks the
project root for any folder that has one and inlines its content into
the ``/tools`` landing page (before ``</body>``), so the popup that lands
on ``/tools?<flag>=1`` can broadcast the resolved username back to the
Word task pane via BroadcastChannel / opener postMessage.

Onboarding a new add-in requires zero project-level changes — just drop
a ``<AddInFolder>/templates/addin_sso_popup_complete.html`` and it will
be auto-included on ``/tools``.
"""

import os

from django import template
from django.conf import settings
from django.utils.safestring import mark_safe

register = template.Library()


# Filename every add-in uses for its SSO popup completion bridge. Kept as a
# constant so the contract is discoverable by tooling and onboarding docs.
ADDIN_SSO_POPUP_FILENAME = "addin_sso_popup_complete.html"

# Folder-name suffixes that indicate a staging / mirror copy of another add-in
# package (e.g. ``FD_Draft_Creation_tst`` is a deploy snapshot of
# ``FD_Draft_Creation``). On DEV these mirrors live alongside the live package
# but their URLs are not routed; including their identical bridge would cause
# duplicate broadcasts on ``/tools``. Suffixes are matched case-insensitively.
_MIRROR_SUFFIXES = (
    "_tst", "_prd", "_prod", "_dev", "_local", "-local", "_bak", "_old",
)


def _is_mirror_folder(name):
    low = name.lower()
    return any(low.endswith(s) for s in _MIRROR_SUFFIXES)


def _iter_addin_bridge_files():
    base = getattr(settings, "BASE_DIR", None)
    if not base or not os.path.isdir(base):
        return
    for name in sorted(os.listdir(base)):
        if name.startswith(".") or name.startswith("_"):
            continue
        if _is_mirror_folder(name):
            continue
        folder = os.path.join(base, name)
        if not os.path.isdir(folder):
            continue
        candidate = os.path.join(folder, "templates", ADDIN_SSO_POPUP_FILENAME)
        if os.path.isfile(candidate):
            yield candidate


@register.simple_tag
def addin_sso_bridges():
    """Concatenate the contents of every add-in's SSO popup completion bridge.

    The bridges are pure HTML/JS partials (no Django template variables), so
    they are read from disk verbatim and emitted as safe markup. If you ever
    need to thread context into a bridge, use Django's ``get_template`` and
    pass ``context.flatten()`` instead.
    """
    chunks = []
    for path in _iter_addin_bridge_files():
        try:
            with open(path, "r", encoding="utf-8") as fh:
                chunks.append(fh.read())
        except OSError:
            continue
    return mark_safe("\n".join(chunks))
