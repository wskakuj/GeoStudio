"""Actual Tk widget/flow smoke tests, using a virtual display in CI.

All clients and credentials are synthetic. No network or local vault access.
"""
import os
import time
from types import SimpleNamespace

import pytest

from geostudio.web_app import firebase_auth as auth
from geostudio.web_app.firebase_login import LoginWindow
from geostudio.web_app.firebase_registration import RegistrationWindow


@pytest.fixture
def root():
    try:
        import tkinter as tk
        window = tk.Tk()
    except (ImportError, RuntimeError) as error:
        if os.environ.get("GEOSTUDIO_REQUIRE_AUTH_UI_TEST"):
            raise
        pytest.skip(str(error))
    except tk.TclError as error:
        if os.environ.get("GEOSTUDIO_REQUIRE_AUTH_UI_TEST"):
            raise
        pytest.skip(str(error))
    errors = []
    window.report_callback_exception = lambda *exc: errors.append(exc)
    window.withdraw()
    try:
        yield window
        assert not errors, [str(e[1]) for e in errors]
    finally:
        try:
            window.destroy()
        except tk.TclError:
            pass


def pump(root, condition, timeout=4):
    until = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > until:
            pytest.fail("Tk flow did not reach expected state")
        root.update()
        time.sleep(.015)


class FakeClient:
    config = SimpleNamespace(admin_url="https://test.workers.dev")
    _registration_input = staticmethod(auth.FirebaseClient._registration_input)

    def __init__(self):
        self.calls = []
        self.verified = False
        self.session = None

    def login(self, email, password):
        self.calls.append(("login", email))
        raise auth.AuthDenied("Nieprawidłowe dane.")

    def reset_password(self, email):
        self.calls.append(("reset", email))

    def restore(self, state):
        self.calls.append(("restore", state["refreshToken"]))
        return auth.Grant(auth.Credentials("test", "id-token", "refresh-token", 3600,
                                           "test@example.invalid"),
                          None, offline=True, offline_unlimited=True)

    def begin_registration(self, email, password, code):
        self.calls.append(("begin", email))
        self.session = auth.RegistrationSession(email, code, "test", "refresh",
                                                email_sent=False)
        return self.session

    def resend_registration(self, session):
        assert session is self.session
        self.calls.append(("resend",))
        session.email_sent = True
        return session

    def finish_registration(self, session):
        assert session is self.session
        self.calls.append(("finish",))
        if not self.verified:
            raise auth.AuthDenied("Potwierdź adres e-mail.")
        return {"ok": True, "active": True, "pending": False}


def test_shared_native_styles_and_login_form(root):
    client = FakeClient()
    login = LoginWindow(root, client, None, force_prompt=True, version="2.0.test")
    root.update()
    assert login.email_field.entry.winfo_ismapped()
    assert login.password_field.entry.winfo_ismapped()
    assert login.register.winfo_ismapped()
    assert login.primary.cget("style") == "GS.Primary.TButton"
    assert login.keep.cget("style") == "GS.TCheckbutton"
    assert login.shell.theme.style.layout("GS.Primary.TButton")
    assert login.primary.winfo_width() >= login.primary.winfo_reqwidth()
    assert login.password_field.entry.winfo_width() > 0
    assert login.shell.heading_label.cget("text") == "Zaloguj się"
    login.password.set("synthetic-secret")
    login.password_field.eye.invoke()
    assert not login.password_field.entry.cget("show")
    login.password_field.eye.invoke()
    assert login.password_field.entry.cget("show")
    login.submit()
    assert not login.busy
    assert "Wpisz" in login.notice.text.cget("text")
    login.email.set("test@example.invalid")
    login.primary.invoke()
    assert login.busy
    assert login.primary.instate(["disabled"])
    assert login.progress.job is not None
    pump(root, lambda: not login.busy)
    assert login.password.get() == ""
    assert "Nieprawidłowe" in login.notice.text.cget("text")
    assert login.progress.job is None
    login.reset.invoke()
    pump(root, lambda: not login.busy)
    assert ("reset", "test@example.invalid") in client.calls
    assert "otrzymasz" in login.notice.text.cget("text")
    login.close()


def test_restore_offline_still_uses_access_gate(root):
    client = FakeClient()
    class Vault:
        def __init__(self):
            self.saved = False
        def load_state(self):
            return {"refreshToken":"synthetic-refresh","lastSeen":0}
        def save(self,*args,**kwargs):
            self.saved = True
        def clear(self):
            pass
    vault = Vault()
    login = LoginWindow(root, client, vault, version="2.0.test")
    pump(root, lambda: login.result is not None)
    assert login.result.status()["active"]
    assert login.result.status()["offlineUnlimited"]
    assert vault.saved
    assert client.calls == [("restore", "synthetic-refresh")]


def test_registration_switches_to_verification_and_reuses_session(root):
    root.deiconify()
    client = FakeClient()
    dialog = RegistrationWindow(root, client, "test@example.invalid", version="2.0.test")
    root.update()
    assert dialog.shell.step_label.cget("text") == "KROK 1 Z 2"
    assert dialog.form.winfo_ismapped()
    assert not dialog.resend.winfo_ismapped()
    assert dialog.primary.cget("style") == "GS.Primary.TButton"
    dialog.primary.invoke()
    assert not dialog.busy
    assert dialog.notice.winfo_ismapped() or dialog.notice.winfo_manager()
    dialog.password.set("synthetic-password")
    dialog.code_field.set("GS-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    dialog.primary.invoke()
    assert dialog.busy
    pump(root, lambda: dialog.page == "verify" and not dialog.busy)
    root.update()
    assert not dialog.form.winfo_ismapped()
    assert dialog.verify.winfo_ismapped()
    assert dialog.shell.step_label.cget("text") == "KROK 2 Z 2"
    assert dialog.recipient.get() == "test@example.invalid"
    assert dialog.password.get() == "" and dialog.code_field.get() == ""
    assert dialog.resend.winfo_ismapped()
    assert not dialog.resend.instate(["disabled"])
    dialog.resend.invoke()
    pump(root, lambda: not dialog.busy)
    assert dialog.resend.instate(["disabled"])
    assert "ponownie" in dialog.notice.text.cget("text")
    dialog.primary.invoke()
    pump(root, lambda: not dialog.busy)
    assert "Potwierdź" in dialog.notice.text.cget("text")
    client.verified = True
    dialog.primary.invoke()
    pump(root, lambda: dialog.result is not None)
    assert dialog.result == ("test@example.invalid", "Konto gotowe! Zaloguj się.")
    assert client.session.refresh_token == "" and client.session.code == ""
    assert client.calls == [("begin","test@example.invalid"),("resend",),("finish",),("finish",)]


def test_registration_close_clears_session_and_returns_resume_hint(root):
    root.deiconify()
    client = FakeClient()
    dialog = RegistrationWindow(root, client, "test@example.invalid")
    dialog.password.set("synthetic-password")
    dialog.code_field.set("GS-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    dialog.primary.invoke()
    pump(root, lambda: dialog.page == "verify" and not dialog.busy)
    dialog.close()
    assert "wznowić" in dialog.result[1]
    assert not client.session.refresh_token and not client.session.code


def test_large_dpi_can_scroll_and_reach_primary(root):
    # Simulate the high-DPI Windows case in a smaller virtual work area.
    root.tk.call("tk", "scaling", 2.2)
    root.deiconify()
    dialog = RegistrationWindow(root, FakeClient(), "test@example.invalid")
    root.update()
    assert dialog.win.winfo_height() <= root.winfo_screenheight()
    assert dialog.shell.canvas.bbox("all")
    if dialog.shell.scroll.winfo_ismapped():
        dialog.shell.canvas.yview_moveto(1)
        root.update()
        assert dialog.shell.canvas.yview()[1] >= .99
    dialog.close()



def test_focus_and_typing_use_native_surfaces(root, monkeypatch):
    from geostudio.web_app import auth_ui
    login=LoginWindow(root,FakeClient(),None,force_prompt=True)
    root.update()
    assert isinstance(login.email_field.surface,auth_ui.Surface)
    assert not hasattr(login.email_field.surface,"canvas")
    assert not login.email.trace_info()
    assert not login.password.trace_info()
    assert login.shell.canvas.bind("<Configure>")==""
    # Prime both small eye icons and then forbid new image allocation.
    login.password_field.eye.invoke()
    login.password_field.eye.invoke()
    root.update()
    def forbidden(*args,**kwargs):
        pytest.fail("Typing/focus must not create bitmaps")
    monkeypatch.setattr(auth_ui.ImageTk,"PhotoImage",forbidden)
    assert login.poll_id is None
    size=login.shell._size
    for i in range(10):
        login.email_field.entry.event_generate("<FocusIn>")
        login.email_field.entry.delete(0,"end")
        login.email_field.entry.insert(0,"test%d@example.invalid"%i)
        login.email_field.entry.event_generate("<FocusOut>")
        login.password_field.entry.event_generate("<FocusIn>")
        login.password.set("synthetic-%d"%i)
        login.password_field.eye.invoke()
        root.update_idletasks()
    assert login.shell._size==size
    assert login.poll_id is None
    assert login.progress.job is None
    login.close()


def test_registration_idle_has_no_polling(root):
    root.deiconify()
    dialog=RegistrationWindow(root,FakeClient(),"test@example.invalid")
    root.update()
    assert dialog.poll_id is None and dialog.resend_id is None
    dialog.password.set("synthetic-password")
    dialog.code_field.set("GS-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")
    dialog.primary.invoke()
    pump(root,lambda:dialog.page=="verify" and not dialog.busy)
    assert dialog.poll_id is None
    assert dialog.resend_id is None
    dialog.resend.invoke()
    pump(root,lambda:not dialog.busy)
    assert dialog.poll_id is None and dialog.resend_id is not None
    dialog.close()
    assert dialog.resend_id is None


def test_layout_requests_are_coalesced_and_do_not_recenter(root,monkeypatch):
    login=LoginWindow(root,FakeClient(),None,force_prompt=True)
    root.update()
    shell=login.shell
    calls=[]
    original=shell._fit
    def tracked():
        calls.append(True)
        return original()
    monkeypatch.setattr(shell,"_fit",tracked)
    for _ in range(20):
        shell.request_fit()
    assert not calls
    root.update_idletasks()
    assert len(calls)==1
    login.close()



def test_status_updates_do_not_enter_nested_event_loop(root,monkeypatch):
    login=LoginWindow(root,FakeClient(),None,force_prompt=True)
    root.update()
    width=login.shell._width
    def forbidden(*args,**kwargs):
        pytest.fail("UI callbacks must not synchronously drain Tk events")
    monkeypatch.setattr(root,"update_idletasks",forbidden)
    for i in range(6):
        login._notice("Błąd testowy. "*((i%3)+1),"error")
        root.update()
        login._notice("")
        root.update()
        assert login.shell._width==width
    login.close()



def test_invite_code_split_matches_worker_format():
    from geostudio.web_app.invite_code_ui import split_code
    groups = ("1234", "ABCD", "0000", "FFFF", "9876", "BEEF", "A1B2", "C3D4")
    canonical = "GS-" + "-".join(groups)
    for code in (canonical, canonical.lower(), "".join(groups),
                 "  gs " + " ".join(groups).lower() + "\n", "GS" + "".join(groups)):
        assert split_code(code) == groups
    for code in ("", "GS-1234", canonical+"A", canonical.replace("A", "Z"),
                 canonical.replace("-", "/"), "GZ-" + "-".join(groups)):
        assert split_code(code) is None


def test_invite_code_typing_focus_and_backspace(root, monkeypatch):
    from geostudio.web_app import auth_ui
    root.deiconify()
    dialog = RegistrationWindow(root, FakeClient(), "test@example.invalid")
    root.update()
    field = dialog.code_field
    assert field.prefix_entry.get() == "GS"
    assert str(field.prefix_entry.cget("state")) == "readonly"
    assert len(field.entries) == 8
    assert all(entry.winfo_ismapped() for entry in field.entries)
    assert field.entries[0].winfo_rooty() < field.entries[4].winfo_rooty()
    assert field.entries[0].winfo_rootx() == field.entries[4].winfo_rootx()
    field.entries[0].focus_force()
    root.update()
    size = dialog.shell._size

    def forbidden(*args, **kwargs):
        pytest.fail("Typing invite codes must not allocate new images")
    monkeypatch.setattr(auth_ui.ImageTk, "PhotoImage", forbidden)
    for char in "a1b2":
        field.entries[0].event_generate("<KeyPress>", keysym=char)
        root.update()
    assert field.entries[0].get() == "A1B2"
    assert root.focus_get() == field.entries[1]
    field.entries[1].event_generate("<KeyPress>", keysym="z")
    root.update()
    assert field.entries[1].get() == ""
    field.entries[1].event_generate("<BackSpace>")
    root.update()
    assert root.focus_get() == field.entries[0]
    assert field.entries[0].get() == "A1B"
    field.entries[0].event_generate("<KeyPress>", keysym="2")
    root.update()
    assert field.entries[0].get() == "A1B2"
    assert root.focus_get() == field.entries[1]
    field.entries[1].insert(0, "12345")
    assert not field.entries[1].get()
    field.entries[1].insert(0, "ZZ")
    assert not field.entries[1].get()
    assert dialog.shell._size == size
    assert dialog.poll_id is None and dialog.resend_id is None
    dialog.close()


def test_invite_code_full_paste_from_any_group_and_submit(root):
    root.deiconify()
    client = FakeClient()
    dialog = RegistrationWindow(root, client, "test@example.invalid")
    root.update()
    field = dialog.code_field
    code = "GS-1234-ABCD-0000-FFFF-9876-BEEF-A1B2-C3D4"
    root.clipboard_clear()
    root.clipboard_append(code.lower())
    field.entries[5].focus_force()
    root.update()
    field.entries[5].event_generate("<<Paste>>")
    root.update()
    assert field.get() == code
    assert [entry.get() for entry in field.entries] == code.split("-")[1:]
    root.clipboard_clear()
    root.clipboard_append(code + "Z")
    field.paste_button.invoke()
    assert field.get() == code
    root.clipboard_clear()
    root.clipboard_append("babe")
    field.entries[2].event_generate("<<Paste>>")
    root.update()
    corrected = code.replace("0000", "BABE")
    assert field.get() == corrected
    field.set_enabled(False)
    root.clipboard_clear()
    root.clipboard_append(code)
    assert not field.paste(0)
    assert field.get() == corrected
    assert all(str(entry.cget("state")) == "disabled" for entry in field.entries)
    field.set_enabled(True)
    field.paste_button.invoke()
    assert field.get() == code
    dialog.password.set("synthetic-password")
    dialog.primary.invoke()
    pump(root, lambda: dialog.page == "verify" and not dialog.busy)
    assert client.session.code == code
    assert field.get() == ""
    assert all(entry.get() == "" for entry in field.entries)
    dialog.close()


def test_incomplete_invite_never_reaches_network(root):
    root.deiconify()
    client = FakeClient()
    dialog = RegistrationWindow(root, client, "test@example.invalid")
    dialog.password.set("synthetic-password")
    dialog.code_field.entries[0].insert(0, "1234")
    dialog.primary.invoke()
    assert not dialog.busy and not client.calls
    assert "osiem" in dialog.notice.text.cget("text")
    assert dialog.password.get() == "synthetic-password"
    dialog.close()



def test_cancelled_login_worker_does_not_keep_tk_controller_alive(root):
    import gc
    import threading
    import weakref

    entered, finish = threading.Event(), threading.Event()
    client = FakeClient()
    def blocked(address, password):
        entered.set()
        finish.wait(5)
        raise auth.AuthDenied("Synthetic denial")
    client.login = blocked
    login = LoginWindow(root, client, None, force_prompt=True)
    login.email.set("test@example.invalid")
    login.password.set("synthetic")
    login.submit()
    try:
        assert entered.wait(2)
        ref = weakref.ref(login)
        login.close()
        del login
        gc.collect()
        # The still-running worker may hold client/queue/strings, but never
        # the controller or its Tcl interpreter through a bound task.
        assert ref() is None
    finally:
        finish.set()


def test_real_dialog_helper_tk_runtime_from_worker(root):
    import gc
    from concurrent.futures import ThreadPoolExecutor
    from geostudio.web_app.native_dialog import run_dialog

    # No real chooser or user interaction: the helper creates and destroys
    # a genuine Tk root in its own process. This tests the same CLI and
    # IPC path used by desktop pickers.
    login = LoginWindow(root, FakeClient(), None, force_prompt=True)
    login.close()
    del login
    gc.collect()
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(run_dialog, "probe").result(timeout=30) is True
