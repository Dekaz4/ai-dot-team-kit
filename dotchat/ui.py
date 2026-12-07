"""Tk desktop. No listening socket. The logged-in OS user controls this process."""
import argparse
import difflib
import os
from pathlib import Path
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from dotkit.config import plan_for
from .forms import form
from .gitops import source
from .providers import URLS
from .runtime import Supervisor, discard, recipient, pending_retry
from .store import StoreDB, check

NAV, PAPER, INK, MUTED, TEAL = "#112b3b", "#f1f5f7", "#142f42", "#546f80", "#066e65"
FONT = "Segoe UI"


def button(parent, text, fn, bg="white", fg=INK):
    return tk.Button(parent, text=text, bg=bg, fg=fg, relief="flat", bd=0, font=(FONT, 10, "bold"),
                     padx=12, pady=8, cursor="hand2", command=fn, activebackground="#d6efe9")


def label(parent, text, bg, fg, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    fg=fg, bg=bg, anchor="w", justify="left", **kw)


class App:
    def __init__(self, win, db, repo=None):
        self.win, self.db, self.sv = win, db, Supervisor()
        self.r = next((r for r in db.rooms.values() if repo and Path(r.root) == repo.resolve()),
                      next(iter(db.rooms.values()), None))
        self.reply = self.snap = None
        self.drafts = {}
        win.title("Dot Chat  ·  AI Dot Team Kit")
        win.geometry("1220x790")
        win.minsize(1000, 640)
        win.configure(bg=PAPER)
        win.protocol("WM_DELETE_WINDOW", self.quit)
        win.report_callback_exception = self.error
        self.left = tk.Frame(win, width=220, bg=NAV)
        self.left.pack(side="left", fill="y")
        self.left.pack_propagate(False)
        self.right = tk.Frame(win, width=255, bg="white", padx=15, pady=18)
        self.right.pack(side="right", fill="y")
        self.right.pack_propagate(False)
        self.center = tk.Frame(win, bg=PAPER)
        self.center.pack(fill="both", expand=True)
        self.top = tk.Frame(self.center, bg="white", padx=20, pady=13)
        self.top.pack(fill="x")
        bottom = tk.Frame(self.center, bg=PAPER, padx=16, pady=13)
        bottom.pack(side="bottom", fill="x")
        self.replybar = button(bottom, "", self.unreply, PAPER, MUTED)
        self.replybar.pack(fill="x")
        button(bottom, "Enviar  ↗", self.send, TEAL, "white").pack(side="right", padx=(10, 0))
        self.entry = tk.Text(bottom, font=(FONT, 11), height=3, wrap="word", bd=0, padx=12, pady=10,
                             highlightthickness=1, highlightbackground="#d7e4e7", fg=INK, undo=True)
        self.entry.pack(fill="x", expand=True)
        self.entry.bind("<Return>", self.enter)
        self.feed = tk.Text(self.center, bg=PAPER, bd=0, padx=22, pady=10, wrap="word", cursor="arrow",
                            font=(FONT, 11), fg=INK, state="disabled")
        scroll = ttk.Scrollbar(self.center, command=self.feed.yview)
        scroll.pack(side="right", fill="y")
        self.feed.configure(yscrollcommand=scroll.set)
        self.feed.pack(fill="both", expand=True)
        self.refresh()
        win.after(360, self.tick)

    def error(self, typ, value, tb):
        messagebox.showerror("Dot Chat", str(value)[:300] if isinstance(value, (ValueError, RuntimeError))
                             else "La acción no se completó. Revisa el proyecto y el formato.", parent=self.win)

    def switch(self, r):
        if self.r:
            self.drafts[self.r.id] = self.entry.get("1.0", "end-1c")
        self.r, self.reply = r, None
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", self.drafts.get(r.id, ""))
        self.entry.edit_reset()
        self.refresh()

    def refresh(self):
        for box in (self.left, self.right, self.top):
            for child in box.winfo_children():
                child.destroy()
        label(self.left, "◈   Dot Chat", NAV, "white", 19, True).pack(fill="x", padx=16, pady=(20, 24))
        label(self.left, "PROYECTOS", NAV, "#9fbac9", 9, True).pack(fill="x", padx=18, pady=8)
        button(self.left, "＋  Vincular proyecto", self.add, "#204658", "white").pack(side="bottom", fill="x",
                                                                                      padx=12, pady=18)
        for r in self.db.rooms.values():
            item = button(self.left, "  " + r.d["name"][:23], lambda r=r: self.switch(r),
                          TEAL if r is self.r else NAV, "white")
            item.configure(anchor="w", wraplength=176, justify="left")
            item.pack(fill="x", pady=2, padx=8)
        if not self.reply:
            self.unreply()
        if not self.r:
            label(self.top, "Tu primer grupo", "white", INK, 17, True).pack(fill="x")
            label(self.top, "Vincula un repositorio local ya incorporado al kit.", "white", MUTED).pack(fill="x")
            button(self.right, "Vincular proyecto", self.add, TEAL, "white").pack(fill="x")
            return
        d = self.r.d
        job = d["job"]
        who = self.db.members[job["mid"]]["name"] if job else ""
        state = ("Parada por confirmar" if job and job["state"] == "unknown" else "Detenido" if d["blocked"]
                 else f"{who} espera al operador del puente" if job and job["state"] == "calling" and job["provider"] == "bridge"
                 else who + (" consulta al equipo…", " revisa el código…", " prepara la propuesta…")[job["consult"]["step"]]
                 if job and job.get("consult") and job["state"] == "calling"
                 else f"Esperando respuesta de {who}…" if job and job["state"] == "calling"
                 else "Error de entrega" if job and job["state"] == "error" else "Respuesta pendiente" if job
                 else "En espera")
        button(self.top, "Reanudar" if d["blocked"] else "Detener", self.stop, "#fff0eb", "#a73e22").pack(side="right")
        if not job and not d["blocked"] and not d["pending"] and d["members"]:
            pending = pending_retry(self.r)
            if pending:
                r = self.r
                button(self.top, "Reintentar #" + str(pending[0]),
                       self.act(lambda: self.sv.retry(r, pending[0])), PAPER, TEAL).pack(side="right", padx=6)
        label(self.top, d["name"], "white", INK, 15, True).pack(fill="x")
        label(self.top, f"{len(d['members'])} agentes   ·   {state}   ·   {time.strftime('%H:%M:%S')}",
              "white", TEAL).pack(fill="x")
        self.render_feed()
        right = self.right
        section = lambda txt: label(right, txt, "white", MUTED, 9, True).pack(fill="x", pady=(10, 5))
        section("PARTICIPANTES")
        people = tk.Listbox(right, height=max(2, min(5, len(d["members"]))), bd=0, highlightthickness=0,
                            font=(FONT, 10), fg=INK, activestyle="none", selectbackground=TEAL)
        for mid in d["members"]:
            m = self.db.members[mid]
            people.insert("end", "@"+m["name"]+"  ·  "+m["profile"])
        people.pack(fill="x")
        people.bind("<<ListboxSelect>>", lambda _: self.mention(people.curselection()))
        people.bind("<Double-Button-1>", lambda _: self.member_info(people.curselection()))
        button(right, "＋ Añadir agente", self.add_member, PAPER).pack(fill="x", pady=5)
        section("TRABAJO DEL KIT")
        try:
            status = self.r.status()
            self.snap = status
        except Exception:
            self.snap = None
            label(right, "No se pudo leer el estado.", "white", "#aa451f").pack(fill="x")
            button(right, "Volver a consultar", self.refresh, PAPER).pack(fill="x")
            return
        t = status["task"]
        detail = ("Sin tarea activa" if not t else t["id"] + "   ·   " + t["phase"] + "\n" + t["owner"]
                  + "   ·   " + t["head"][:9])
        label(right, detail, "white", INK, 10, True, wraplength=213).pack(fill="x", pady=4)
        button(right, "Estado y versiones", self.details, PAPER).pack(fill="x", pady=2)
        if d["pending"]:
            button(right, "Recuperar operación", self.act(self.r.replay), TEAL, "white").pack(fill="x")
        elif not d["blocked"]:
            if job and job["state"] in ("ready", "error"):
                if job["state"] == "ready":
                    button(right, "Examinar propuesta", self.preview, TEAL, "white").pack(fill="x", pady=3)
                button(right, "Descartar turno", self.act(lambda: discard(self.r)), PAPER).pack(fill="x")
            elif not job:
                if not t:
                    draft = d.get("draft")
                    if draft and draft["message"] == self.r.last_human() and draft["state"] == status["state_commit"]:
                        button(right, "Preparar mejora", lambda: self.new_work(draft), TEAL, "white").pack(fill="x", pady=3)
                    elif d["members"]:
                        button(right, "Consultar al equipo", self.consult, PAPER, TEAL).pack(fill="x", pady=3)
                    button(right, "Nueva mejora", self.new_work, TEAL, "white").pack(fill="x", pady=4)
                elif d["work"] and t["id"] == d["work"]["id"]:
                    text = dict(define="Confirmar criterios", execute="Pedir cambio", verify="Pedir revisión",
                                close="Comprobar integración")[t["phase"]]
                    button(right, text, self.turn, TEAL, "white").pack(fill="x", pady=4)
        section("CONSUMO")
        lim = d["limits"]
        usage = f"{d['tokens']} tokens declarados" if d["tokens"] else "Tokens sin informar"
        label(right, f"{d['count']} de {lim['calls']} intervenciones · {d['tools']} operaciones\n{usage}\n"
              f"{d['reserved']} de {lim['total']} de salida reservados", "white", MUTED, 9).pack(fill="x")
        button(right, "Ajustar límites", self.budget, PAPER).pack(fill="x", pady=7)
        if not t and not job and not d["blocked"]:
            button(right, "Nuevo debate", self.act(self.r.new_discussion), PAPER).pack(fill="x")
        button(right, "Actualizar", self.refresh, PAPER).pack(side="bottom", fill="x")

    def render_feed(self):
        f = self.feed
        f.configure(state="normal")
        f.delete("1.0", "end")
        for e in self.r.events():
            i, author = e["id"], e["author"]
            mine, agent = e.get("human"), e.get("member")
            if not (mine or agent):
                if e.get("inspection"):
                    f.tag_configure("inspection", background="#e1f2f0", foreground=TEAL,
                                    font=(FONT, 10), spacing1=6, spacing3=6, lmargin1=9, lmargin2=9)
                    f.insert("end", author+" · "+e["text"]+"\n", "inspection")
                    continue
                if e.get("notice"):
                    f.tag_configure("notice", background="#ffede3", foreground="#8b341a",
                                    font=(FONT, 10, "bold"), spacing1=9, spacing3=9)
                    f.insert("end", e["text"] + "\n", "notice")
                    continue
                f.tag_configure("log", foreground=MUTED, font=(FONT, 9), spacing1=6, spacing3=6)
                msg = e["text"].split("\n")[0]
                if e.get("run"):
                    msg = msg.replace(e["run"], e["run"][:8])
                tag = "event"+str(i)
                mark = "✓" if e.get("exit_code") == 0 else "·"
                f.insert("end", mark + "  " + author + "   ·   " + msg[:90] + "   ›\n", ("log", tag))
                f.tag_bind(tag, "<Button-1>", lambda _, e=e: self.show_event(e))
                continue
            bg = "#d9f3eb" if mine else "#ffffff"
            align = "right" if mine else "left"
            name, body, link = ("name"+str(i), "body"+str(i), "link"+str(i))
            f.tag_configure(name, justify=align, foreground=TEAL if mine else "#275b97",
                            font=(FONT, 10, "bold"), spacing1=12, spacing3=3)
            f.tag_configure(body, justify=align, background=bg, lmargin1=10, lmargin2=10,
                            rmargin=12, spacing1=6, spacing2=3, spacing3=7)
            f.tag_configure(link, justify=align, foreground=MUTED, font=(FONT, 9), spacing1=4, spacing3=8)
            stamp = time.strftime("%H:%M", time.localtime(e["at"]))
            target = e.get("responds_to") or e.get("reply")
            stage = " · " + e["stage"] if e.get("stage") else ""
            f.insert("end", "●  "+author+stage+"    "+stamp+("    ↪ #"+str(target) if target else "")+"\n", name)
            f.insert("end", e["text"]+"\n", body)
            f.insert("end", (e.get("model","") + "   #" + str(i) + "  ·  Responder\n").strip(" ") , link)
            f.tag_bind(link, "<Button-1>", lambda _, n=i: self.respond(n))
            f.tag_bind(name, "<Button-1>", lambda _, e=e: self.show_event(e))
        f.configure(state="disabled")
        f.see("end")

    def show_event(self, e):
        self.viewer(e["author"], e["text"] + "\n\n" + "\n".join(f"{k}  {v}" for k, v in e.items() if k != "text"))

    def viewer(self, title, text, apply=None):
        pop = tk.Toplevel(self.win)
        pop.title(title)
        pop.geometry("740x540")
        if apply:
            def accept():
                pop.destroy()
                self.act(apply)()
            button(pop, "Confirmar esta entrega", accept, TEAL, "white").pack(side="bottom", fill="x")
        view = tk.Text(pop, wrap="word", bd=0, padx=20, pady=15, font=("Consolas", 10))
        view.pack(fill="both", expand=True)
        view.insert("1.0", text)
        view.configure(state="disabled")

    def act(self, fn):
        def run():
            try:
                fn()
            finally:
                self.refresh()
        return run

    def unreply(self):
        self.reply = None
        mid = recipient(self.r) if self.r else None
        if mid:
            m = self.db.members[mid]
            hint = (f"Responde {m['name']} · {m['provider']}   |   @nombre para elegir otro agente"
                    if m["provider"] != "bridge" else f"{m['name']} · Puente manual, requiere un operador conectado")
        else:
            hint = "Añade un agente al grupo para recibir respuestas"
        self.replybar.configure(text=hint)

    def respond(self, n):
        self.reply = n
        mid = recipient(self.r, n)
        name = self.db.members[mid]["name"] if mid else "sin agente"
        self.replybar.configure(text=f"Responder a #{n} · {name}    ×")
        self.entry.focus_set()

    def mention(self, selection):
        if selection:
            self.entry.insert("insert", "@"+self.db.members[self.r.d["members"][selection[0]]]["name"]+" ")
            self.entry.focus_set()

    def member_info(self, selection):
        if selection:
            m = self.db.members[self.r.d["members"][selection[0]]]
            self.viewer(m["name"], "\n".join(f"{k}  {v}" for k, v in m.items()) +
                        "\n\nSolo conversación por defecto. Los permisos se asignan al iniciar una tarea.")

    def enter(self, e):
        if not e.state & 1:
            self.send()
            return "break"

    def send(self):
        text = self.entry.get("1.0", "end-1c").strip()
        if text and self.r:
            self.sv.send(self.r, text, self.reply)
            self.entry.delete("1.0", "end")
            self.entry.edit_reset()
            self.unreply()
            self.refresh()

    def add(self):
        path = filedialog.askdirectory(title="Selecciona la raíz del proyecto del kit")
        if path:
            self.switch(self.db.register(path))

    def add_member(self):
        others = {m["name"]+" · "+m["model"]+" · "+i[:5]: i for i, m in self.db.members.items()
                  if i not in self.r.d["members"]}
        if others:
            result = form(self.win, "Añadir agente", [("Catálogo", ["Crear perfil de conversación", *others])])
            if not result:
                return
            if result[0] in others:
                self.act(lambda: self.r.attach(others[result[0]]))()
                return
        data = form(self.win, "Nuevo agente", [
            ("Nombre sin espacios", ""), ("Perfil", [*self.snap["available"], "invitado"]),
            ("Proveedor", [*URLS, "bridge"]), ("Alias de conexión", "DEFAULT"),
            ("Modelo", ""), ("Instrucciones y especialidad", "")],
            "Usa un alias de entorno. Nunca pegues la clave. El agente recibe el contexto del grupo al invocarlo.")
        if data:
            self.act(lambda: self.r.attach(self.db.member(*data)))()

    def details(self):
        import json
        self.viewer("Estado del kit", self.r.root + "\n" + json.dumps(self.r.status(), ensure_ascii=False, indent=2))

    def budget(self):
        data = form(self.win, "Límites de la mejora",
                    list(zip(["Intervenciones", "Duración en segundos", "Salida por llamada", "Reserva total de salida"],
                             map(str, self.r.d["limits"].values()))),
                    "Límites locales de salida. El proveedor puede contabilizar el contexto por separado.")
        if data:
            self.act(lambda: self.r.limits(*map(int, data)))()

    def consult(self):
        self.act(lambda: self.sv.send(self.r, "Revisa el código y propón una mejora"))()

    def new_work(self, draft=None):
        _, state = self.r.state()
        conf = state["config"]
        report = draft["report"] if draft else {}
        data = form(self.win, "Nueva mejora", [("Objetivo", report.get("title", "")),
                    ("Criterios separados con |", " | ".join(report.get("criteria", []))),
                    ("Competencias separadas con coma", ", ".join(conf["brief"]["task_needs"])),
                    ("Archivo versionado, relativo al proyecto", report.get("path", ""))],
                    "El agente de ejecución y el revisor recibirán este archivo. Elige contenido sin secretos.")
        if not data:
            return
        title, criteria, skills, path = data
        needs = [x.strip() for x in skills.split(",")]
        plan = plan_for(conf, needs)
        binds = {}
        for role in [*plan["execute"], plan["verify"]]:
            valid = {self.db.members[m]["name"]:m for m in self.r.d["members"] if self.db.members[m]["profile"] == role}
            check(valid, "Añade primero un agente con perfil " + role)
            prior = [mid for mid in (draft["lead"], draft["reviewer"]) if mid in valid.values()] if draft else []
            if prior:
                binds[role] = prior[0]
            elif len(valid) == 1:
                binds[role] = next(iter(valid.values()))
            else:
                result = form(self.win, "Responsable", [(role, list(valid))])
                if not result:
                    return
                binds[role] = valid[result[0]]
        team = "\n".join(f"{k}  ·  {self.db.members[v]['name']}" for k,v in binds.items())
        if messagebox.askokcancel("Autorizar equipo", team+"\n\nArchivo compartido con estos agentes\n"+path):
            self.act(lambda: self.r.start(title, [x.strip() for x in criteria.split("|")], needs, path, binds, draft))()

    def turn(self):
        t = self.snap["task"]
        if t["phase"] in ("define", "close"):
            if messagebox.askokcancel(t["title"], "\n".join(t["criteria"])):
                self.act(self.r.coordinate)()
        else:
            self.act(lambda: self.sv.begin(self.r, operational=True))()

    def preview(self):
        room = self.r
        job, w = room.d["job"], room.d["work"]
        text = job["answer"]["text"] + "\n\n" + job["sha"] + "\n"
        if job["phase"] == "execute":
            old = source(room.root, job["sha"], w["path"])
            text += "\n".join(difflib.unified_diff(old.splitlines(), job["answer"]["content"].splitlines(),
                                                   "anterior", w["path"], lineterm=""))
        else:
            text += "\n" + job["answer"]["decision"]
        def apply():
            check(room is self.r and room.d["job"] is job, "La propuesta cambió. Vuelve a abrirla.")
            room.apply()
        self.viewer("Entregar al kit", text, apply)

    def stop(self):
        if self.r.d["blocked"]:
            if messagebox.askokcancel("Recuperación", "Confirma que ha terminado también la ejecución externa."):
                self.act(lambda: self.sv.resume(self.r, confirmed=True))()
        else:
            self.act(lambda: self.sv.stop(self.r))()

    def tick(self):
        try:
            for room in self.db.rooms.values():
                if self.sv.tick(room) and room is self.r:
                    self.refresh()
        finally:
            self.win.after(450, self.tick)

    def quit(self):
        for room in self.db.rooms.values():
            if room.d["job"] and room.d["job"]["state"] == "calling":
                self.sv.stop(room)
        self.db.close()
        self.win.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=Path.home() / ".dotchat")
    parser.add_argument("--repo", type=Path)
    args = parser.parse_args()
    win = tk.Tk()
    try:
        db = StoreDB(args.data)
        if args.repo and not any(Path(r.root) == args.repo.resolve() for r in db.rooms.values()):
            db.register(args.repo)
        App(win, db, args.repo)
    except Exception as exc:
        messagebox.showerror("Dot Chat", str(exc)[:220])
        win.destroy()
        return
    win.mainloop()
