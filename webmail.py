"""Windows accessibility bridge for a new browser compose window."""
import time
import urllib.parse
import uuid

SERVICES = {
    "Gmail": ("mail.google.com", "/mail/u/0/#inbox?compose=new"),
    "Outlook.com": ("outlook.live.com", "/mail/0/deeplink/compose?subject="),
    "Microsoft 365": ("outlook.office.com", "/mail/deeplink/compose?subject="),
}
BODY_NAMES = ("message body", "message content", "ileti gövdesi", "mesaj gövdesi",
              "ileti içeriği", "mesaj içeriği", "e-posta gövdesi")


def compose_target(service):
    host, route = SERVICES.get(service, SERVICES["Gmail"])
    if host == "mail.google.com":
        return "https://" + host + route, host, None
    subject = "MultiSnap " + uuid.uuid4().hex[:8]
    return "https://" + host + route + urllib.parse.quote(subject), host, subject


def document_origin(auto, doc, host):
    url = doc.GetPropertyValue(auto.PropertyId.ValueValueProperty)
    if not isinstance(url, str):
        return False
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != host or parsed.port not in (None, 443):
        return False
    if host == "mail.google.com":
        return parsed.path == "/mail/u/0/" and parsed.fragment.startswith("inbox?compose=")
    return True


def find_body(auto, host, subject):
    # Only inspect the active document. Other tabs and existing drafts are out of scope.
    doc = auto.GetFocusedControl()
    dialog = None
    for _ in range(40):
        if not doc:
            return None
        if doc.ControlType == auto.ControlType.DocumentControl:
            break
        if subject is None and dialog is None and doc.AriaRole == "dialog":
            dialog = doc
        doc = doc.GetParentControl()
    else:
        return None
    if doc.GetTopLevelControl().NativeWindowHandle != auto.GetForegroundWindow():
        return None
    if not document_origin(auto, doc, host):
        return None
    # Gmail focuses the recipient in the new compose dialog. Never scan the
    # inbox or choose a body from a different draft, even with multiple drafts open.
    scope = doc
    if subject is None:
        if dialog is None or dialog.IsOffscreen:
            return None
        fragment = urllib.parse.urlsplit(doc.GetPropertyValue(auto.PropertyId.ValueValueProperty)).fragment
        if fragment != "inbox?compose=new":
            return None
        scope = dialog
    matched = False
    bodies = []
    for index, (node, _) in enumerate(auto.WalkControl(scope, maxDepth=36)):
        if index >= 900:
            return None
        if node.ControlType != auto.ControlType.EditControl and node.AriaRole != "textbox":
            continue
        if node.IsOffscreen:
            continue
        name = node.Name.lower().replace("i\u0307", "i").strip()
        if name.startswith(BODY_NAMES):
            bodies.append(node)
        elif subject is None:
            if name in ("konu", "subject"):
                matched = node.GetPropertyValue(auto.PropertyId.ValueValueProperty) == ""
        elif node.GetPropertyValue(auto.PropertyId.ValueValueProperty) == subject:
            matched = True
    if matched and len(bodies) == 1:
        return doc, bodies[0]
    return None


def paste_images(auto, host, subject, paths, cancelled, copy_image, paste, sequence):
    deadline = time.monotonic() + 25
    while not cancelled.wait(0.4) and time.monotonic() < deadline:
        try:
            target = find_body(auto, host, subject)
        except Exception:
            continue  # Browser accessibility tree is being rebuilt.
        if target:
            break
    else:
        return 0

    doc, body = target
    window = doc.GetTopLevelControl().NativeWindowHandle
    if cancelled.is_set() or window != auto.GetForegroundWindow() or not document_origin(auto, doc, host):
        return 0
    body.SetFocus()
    expected = body.GetRuntimeId()

    def ready():
        return (not cancelled.is_set() and window == auto.GetForegroundWindow()
                and document_origin(auto, doc, host)
                and auto.GetFocusedControl().GetRuntimeId() == expected
                and body.HasKeyboardFocus)

    count = 0
    for path in paths:
        if cancelled.wait(0.25) or not ready() or not copy_image(path):
            break
        clipboard = sequence()
        if not ready() or sequence() != clipboard or paste() != 4:
            break
        count += 1
        if count < len(paths) and (cancelled.wait(1.0) or sequence() != clipboard):
            break
    return count
