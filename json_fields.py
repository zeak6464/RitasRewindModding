"""Edit any game JSON document as fields instead of raw text."""

from __future__ import annotations

import copy
import json
import math
import re
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk


NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
KINDS = ("String", "Number", "Boolean", "Null", "Object", "List")


def detect_indent(text: str) -> str:
    for line in text.splitlines()[1:]:
        if not line.strip():
            continue
        width = len(line) - len(line.lstrip(" \t"))
        if width:
            return line[:width]
        break
    return "\t"


def kind_label(value) -> str:
    if isinstance(value, bool):
        return "Boolean"
    if isinstance(value, (int, float)):
        return "Number"
    if isinstance(value, str):
        return "String"
    if value is None:
        return "Null"
    if isinstance(value, dict):
        return "Object"
    if isinstance(value, list):
        return "List"
    raise TypeError(f"Unsupported JSON value: {type(value).__name__}")


def preview(value) -> str:
    if isinstance(value, dict):
        return f"{len(value)} fields"
    if isinstance(value, list):
        return f"{len(value)} items"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 64 else text[:61] + "…"


def parse_number(text: str):
    token = text.strip()
    if not NUMBER.fullmatch(token):
        raise ValueError("Enter a number.")
    if any(mark in token for mark in ".eE"):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("Enter a number.")
        return value
    return int(token)


def seed_value(value, kind: str):
    if kind == "String":
        if isinstance(value, str):
            return value
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return json.dumps(value)
        return ""
    if kind == "Number":
        if isinstance(value, str):
            try:
                return parse_number(value)
            except ValueError:
                return 0
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return value
    if kind == "Boolean":
        if isinstance(value, str):
            return value.strip().casefold() == "true"
        return value if isinstance(value, bool) else False
    if kind == "Null":
        return None
    if kind == "Object":
        return value if isinstance(value, dict) else {}
    if kind == "List":
        return value if isinstance(value, list) else []
    raise ValueError(f"Choose a JSON type: {kind}")


def blank_like(value):
    if isinstance(value, dict):
        return {key: blank_like(item) for key, item in value.items()}
    if isinstance(value, list):
        return [blank_like(item) for item in value]
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return 0
    if isinstance(value, str):
        return ""
    return None


def same(left, right) -> bool:
    return type(left) is type(right) and left == right


class JsonDocument:
    def __init__(self, data):
        self.data = data
        self.undo: list[tuple[object, tuple]] = []

    def get(self, path: tuple):
        node = self.data
        for part in path:
            node = node[part]
        return node

    def has(self, path: tuple) -> bool:
        try:
            self.get(path)
        except (KeyError, IndexError, TypeError):
            return False
        return True

    def push(self, path: tuple) -> None:
        self.undo.append((copy.deepcopy(self.data), path))
        del self.undo[:-40]

    def restore(self):
        if not self.undo:
            return None
        self.data, path = self.undo.pop()
        return path

    def dump(self, indent: str) -> str:
        return json.dumps(self.data, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"

    def replace(self, path: tuple, value, name: str | None):
        current = self.get(path)
        parent = None if not path else self.get(path[:-1])
        renaming = name is not None and isinstance(parent, dict) and name != path[-1]
        if renaming and not name:
            raise ValueError("Enter a field name.")
        if renaming and name in parent:
            raise ValueError(f"{name} already exists.")
        if not renaming and same(current, value):
            return path, False
        self.push(path)
        if renaming:
            items = [(name if key == path[-1] else key, item) for key, item in parent.items()]
            parent.clear()
            parent.update(items)
            parent[name] = value
            return path[:-1] + (name,), True
        if not path:
            self.data = value
        else:
            parent[path[-1]] = value
        return path, True

    def container_path(self, path: tuple) -> tuple:
        if isinstance(self.get(path), (dict, list)):
            return path
        if not path:
            raise ValueError("Select an object or list first.")
        return path[:-1]

    def add_field(self, path: tuple, key: str) -> tuple:
        if not key:
            raise ValueError("Enter a field name.")
        target = self.container_path(path)
        value = self.get(target)
        if not isinstance(value, dict):
            raise ValueError("Select an object to add a field.")
        if key in value:
            raise ValueError(f"{key} already exists.")
        self.push(path)
        value[key] = None
        return target + (key,)

    def add_item(self, path: tuple) -> tuple:
        target = self.container_path(path)
        value = self.get(target)
        if not isinstance(value, list):
            raise ValueError("Select a list to add an item.")
        self.push(path)
        value.append(blank_like(value[-1]) if value else None)
        return target + (len(value) - 1,)

    def duplicate(self, path: tuple) -> tuple:
        if not path:
            raise ValueError("Select a field to duplicate.")
        parent = self.get(path[:-1])
        value = copy.deepcopy(self.get(path))
        self.push(path)
        if isinstance(parent, list):
            index = path[-1] + 1
            parent.insert(path[-1] + 1, value)
            return path[:-1] + (index,)
        key = path[-1]
        copy_key = f"{key}_copy"
        number = 2
        while copy_key in parent:
            copy_key = f"{key}_copy{number}"
            number += 1
        items = []
        for existing, item in parent.items():
            items.append((existing, item))
            if existing == key:
                items.append((copy_key, value))
        parent.clear()
        parent.update(items)
        return path[:-1] + (copy_key,)

    def remove(self, path: tuple) -> tuple:
        if not path:
            raise ValueError("Select a field to remove.")
        parent = self.get(path[:-1])
        self.push(path)
        if isinstance(parent, list):
            del parent[path[-1]]
            if not parent:
                return path[:-1]
            return path[:-1] + (min(path[-1], len(parent) - 1),)
        del parent[path[-1]]
        return path[:-1]

    def move(self, path: tuple, delta: int) -> tuple:
        if not path:
            return path
        parent = self.get(path[:-1])
        if isinstance(parent, list):
            index = path[-1]
            target = index + delta
            if not 0 <= target < len(parent):
                return path
            self.push(path)
            parent[index], parent[target] = parent[target], parent[index]
            return path[:-1] + (target,)
        keys = list(parent)
        index = keys.index(path[-1])
        target = index + delta
        if not 0 <= target < len(keys):
            return path
        self.push(path)
        keys[index], keys[target] = keys[target], keys[index]
        ordered = {key: parent[key] for key in keys}
        parent.clear()
        parent.update(ordered)
        return path

    def find(self, query: str) -> list[tuple]:
        found = []

        def walk(value, path):
            if path:
                label = f"[{path[-1]}]" if isinstance(path[-1], int) else str(path[-1])
                haystack = label.casefold()
                if not isinstance(value, (dict, list)):
                    haystack = f"{haystack} {preview(value).casefold()}"
                if query in haystack:
                    found.append(path)
            if isinstance(value, dict):
                for key, item in value.items():
                    walk(item, path + (key,))
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    walk(item, path + (index,))

        walk(self.data, ())
        return found


class JsonFields(ttk.Frame):
    def __init__(self, master, on_change, on_status=None):
        super().__init__(master)
        self.on_change = on_change
        self.on_status = on_status
        self.document: JsonDocument | None = None
        self.paths: dict[str, tuple] = {}
        self.by_path: dict[tuple, str] = {}
        self.loaded: set[str] = set()
        self.root_id = None
        self.current_iid = None
        self.pending = False
        self.suspend = False
        self.multiline = False
        self.find_at = -1
        self.make_ui()

    @property
    def active(self) -> bool:
        return self.document is not None

    def make_ui(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        for text, action in (
            ("Add", self.add_child), ("Duplicate", self.duplicate), ("Remove", self.remove),
            ("Up", lambda: self.move(-1)), ("Down", lambda: self.move(1)), ("Undo", self.undo),
        ):
            ttk.Button(bar, text=text, command=action).pack(side="left", padx=(0, 4))
        ttk.Label(bar, text="Find").pack(side="left", padx=(8, 4))
        self.find_var = tk.StringVar()
        find = ttk.Entry(bar, textvariable=self.find_var, width=16)
        find.pack(side="left")
        find.bind("<Return>", lambda _event: self.find_next())
        ttk.Button(bar, text="Next", command=self.find_next).pack(side="left", padx=(4, 0))
        self.find_var.trace_add("write", lambda *_args: setattr(self, "find_at", -1))

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True)
        tree_frame, editor = ttk.Frame(body), ttk.Frame(body, padding=(8, 0, 0, 0))
        body.add(tree_frame, weight=3)
        body.add(editor, weight=2)
        self.tree = ttk.Treeview(tree_frame, columns=("value",), selectmode="browse")
        self.tree.heading("#0", text="Field")
        self.tree.heading("value", text="Value")
        self.tree.column("#0", width=180, minwidth=90)
        self.tree.column("value", width=140, minwidth=70)
        scroll = ttk.Scrollbar(tree_frame, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewOpen>>", self.on_open)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Delete>", lambda _event: self.remove())

        self.path_label = tk.StringVar(value="Open a JSON file.")
        ttk.Label(editor, textvariable=self.path_label, style="Muted.TLabel", wraplength=260).pack(
            anchor="w", pady=(0, 8))
        form = ttk.Frame(editor)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="Name").grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(form, textvariable=self.name_var)
        self.name_entry.grid(row=0, column=1, sticky="ew", pady=(0, 4))
        self.name_entry.bind("<Return>", lambda _event: self.apply())
        ttk.Label(form, text="Type").grid(row=1, column=0, sticky="w", pady=(0, 4))
        self.type_var = tk.StringVar()
        self.type_box = ttk.Combobox(form, textvariable=self.type_var, state="readonly", values=KINDS)
        self.type_box.grid(row=1, column=1, sticky="ew", pady=(0, 4))
        self.type_box.bind("<<ComboboxSelected>>", self.on_type)
        ttk.Label(form, text="Value").grid(row=2, column=0, sticky="nw")
        self.value_host = ttk.Frame(form)
        self.value_host.grid(row=2, column=1, sticky="nsew")
        self.value_var = tk.StringVar()
        self.bool_var = tk.StringVar(value="true")
        self.value_entry = ttk.Entry(self.value_host, textvariable=self.value_var)
        self.value_entry.bind("<Return>", lambda _event: self.apply())
        self.bool_box = ttk.Combobox(self.value_host, textvariable=self.bool_var, state="readonly",
                                     values=("true", "false"))
        self.value_text = tk.Text(self.value_host, height=6, wrap="word", undo=True, bg="#1a2432",
                                  fg="#edf2f9", insertbackground="#edf2f9", selectbackground="#31616b",
                                  font=("Consolas", 10), padx=6, pady=4, relief="flat")
        self.value_text.bind("<<Modified>>", self.note_text)
        self.null_label = ttk.Label(self.value_host, text="No value", style="Muted.TLabel")
        self.container_label = ttk.Label(self.value_host, text="", style="Muted.TLabel", wraplength=240)
        ttk.Button(editor, text="Apply", command=self.apply).pack(anchor="e", pady=(8, 0))
        for variable in (self.name_var, self.value_var, self.bool_var):
            variable.trace_add("write", self.mark_pending)

    def report(self, message: str) -> None:
        if self.on_status:
            self.on_status(message)

    def load(self, data) -> None:
        self.document = JsonDocument(data)
        self.pending = False
        self.find_at = -1
        self.rebuild(())

    def clear(self) -> None:
        self.document = None
        self.pending = False
        self.paths.clear()
        self.by_path.clear()
        self.loaded.clear()
        self.root_id = None
        self.current_iid = None
        self.tree.delete(*self.tree.get_children())
        self.path_label.set("Open a JSON file.")

    def dump(self, indent: str) -> str:
        if self.document is None:
            raise ValueError("Open a JSON file first.")
        path, structural = self.write_inspector()
        if structural:
            self.rebuild(path)
        return self.document.dump(indent)

    def mark_pending(self, *_args) -> None:
        if self.suspend or self.document is None or self.pending:
            return
        self.pending = True
        self.on_change()

    def note_text(self, _event=None) -> None:
        if not self.value_text.edit_modified():
            return
        self.value_text.edit_modified(False)
        self.mark_pending()

    def current_path(self) -> tuple:
        if self.current_iid in self.paths:
            return self.paths[self.current_iid]
        return ()

    def read_value(self):
        kind = self.type_var.get()
        current = self.document.get(self.current_path())
        if kind == "String":
            return self.value_text.get("1.0", "end-1c") if self.multiline else self.value_var.get()
        if kind == "Number":
            return parse_number(self.value_var.get())
        if kind == "Boolean":
            return self.bool_var.get() == "true"
        if kind == "Null":
            return None
        if kind == "Object":
            return current if isinstance(current, dict) else {}
        if kind == "List":
            return current if isinstance(current, list) else []
        raise ValueError("Choose a JSON type.")

    def write_inspector(self):
        path = self.current_path()
        if not self.pending:
            return path, False
        name = self.name_var.get() if str(self.name_entry.cget("state")) != "disabled" else None
        before = self.document.get(path)
        value = self.read_value()
        new_path, changed = self.document.replace(path, value, name)
        self.pending = False
        if not changed:
            return new_path, False
        structural = new_path != path or kind_label(before) != kind_label(value)
        if not structural and self.current_iid in self.paths:
            self.tree.set(self.current_iid, "value", preview(value))
        self.on_change()
        return new_path, structural

    def commit(self):
        if self.document is None:
            return None
        try:
            path, structural = self.write_inspector()
        except ValueError as error:
            messagebox.showerror("JSON field", str(error), parent=self.winfo_toplevel())
            return None
        if structural:
            self.rebuild(path)
        return path

    def apply(self):
        self.commit()

    def on_type(self, _event=None):
        if self.suspend or self.document is None or self.current_iid not in self.paths:
            return
        current = self.document.get(self.current_path())
        kind = self.type_var.get()
        if kind == kind_label(current):
            self.show_value(kind, current)
            return
        if isinstance(current, (dict, list)) and current:
            if not messagebox.askyesno(
                "Replace nested JSON", "Changing the type removes the nested fields.",
                parent=self.winfo_toplevel(),
            ):
                self.suspend = True
                self.type_var.set(kind_label(current))
                self.suspend = False
                return
        self.show_value(kind, seed_value(current, kind))
        self.pending = True
        self.on_change()

    def on_select(self, _event=None):
        if self.suspend:
            return
        chosen = self.tree.selection()
        if not chosen or chosen[0] not in self.paths:
            return
        if chosen[0] == self.current_iid:
            return
        target = self.paths[chosen[0]]
        if self.pending:
            try:
                edited, structural = self.write_inspector()
            except ValueError as error:
                messagebox.showerror("JSON field", str(error), parent=self.winfo_toplevel())
                self.suspend = True
                if self.current_iid and self.tree.exists(self.current_iid):
                    self.tree.selection_set(self.current_iid)
                self.suspend = False
                return
            if structural:
                self.rebuild(target if self.document.has(target) else edited)
                return
        self.show(chosen[0])

    def on_open(self, _event=None):
        iid = self.tree.focus()
        if iid in self.paths:
            self.ensure(iid)

    def show(self, iid: str) -> None:
        self.current_iid = iid
        path = self.paths[iid]
        value = self.document.get(path)
        parent = None if not path else self.document.get(path[:-1])
        parts = [f"[{part}]" if isinstance(part, int) else str(part) for part in path]
        self.path_label.set(" / ".join(parts) if parts else "Document")
        label = "Document" if not path else parts[-1]
        self.suspend = True
        self.name_var.set(label)
        self.name_entry.configure(state="normal" if isinstance(parent, dict) else "disabled")
        self.type_var.set(kind_label(value))
        self.show_value(kind_label(value), value)
        self.pending = False
        self.suspend = False

    def show_value(self, kind: str, value) -> None:
        for widget in (self.value_entry, self.bool_box, self.value_text, self.null_label, self.container_label):
            widget.pack_forget()
        self.multiline = False
        if kind == "String":
            text = value if isinstance(value, str) else ""
            if "\n" in text or len(text) > 60:
                self.multiline = True
                self.value_text.pack(fill="both", expand=True)
                self.value_text.delete("1.0", "end")
                self.value_text.insert("1.0", text)
                self.value_text.edit_modified(False)
            else:
                self.value_entry.pack(fill="x")
                self.value_var.set(text)
        elif kind == "Number":
            shown = json.dumps(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else ""
            self.value_entry.pack(fill="x")
            self.value_var.set(shown)
        elif kind == "Boolean":
            self.bool_box.pack(fill="x")
            self.bool_var.set("true" if value is True else "false")
        elif kind == "Null":
            self.null_label.pack(anchor="w")
        else:
            count = len(value) if isinstance(value, (dict, list)) else 0
            word = "fields" if kind == "Object" else "items"
            self.container_label.configure(text=f"{count} {word}. Use Add for another one.")
            self.container_label.pack(anchor="w")

    def add_node(self, parent: str, path: tuple, label: str) -> str:
        iid = self.tree.insert(parent, "end", text=label, values=(preview(self.document.get(path)),))
        self.paths[iid] = path
        self.by_path[path] = iid
        value = self.document.get(path)
        if isinstance(value, (dict, list)) and len(value):
            self.tree.insert(iid, "end")
        return iid

    def ensure(self, iid: str) -> None:
        if iid in self.loaded:
            return
        for child in self.tree.get_children(iid):
            if child not in self.paths:
                self.tree.delete(child)
        path = self.paths[iid]
        value = self.document.get(path)
        if isinstance(value, dict):
            for key in value:
                self.add_node(iid, path + (key,), str(key))
        elif isinstance(value, list):
            for index in range(len(value)):
                self.add_node(iid, path + (index,), f"[{index}]")
        self.loaded.add(iid)

    def expanded_paths(self) -> list[tuple]:
        if self.root_id is None or not self.tree.exists(self.root_id):
            return [()]
        found = []

        def walk(iid):
            if self.tree.item(iid, "open"):
                found.append(self.paths[iid])
                for child in self.tree.get_children(iid):
                    if child in self.paths:
                        walk(child)

        walk(self.root_id)
        return found

    def expand_to(self, path: tuple) -> str:
        iid = self.root_id
        for depth in range(1, len(path) + 1):
            self.tree.item(iid, open=True)
            self.ensure(iid)
            iid = self.by_path[path[:depth]]
        return iid

    def rebuild(self, select: tuple) -> None:
        opened = [path for path in self.expanded_paths() if self.document.has(path)]
        self.tree.delete(*self.tree.get_children())
        self.paths.clear()
        self.by_path.clear()
        self.loaded.clear()
        self.root_id = self.add_node("", (), "Document")
        self.suspend = True
        try:
            self.tree.item(self.root_id, open=True)
            self.ensure(self.root_id)
            for path in sorted(opened, key=len):
                if path and self.document.has(path):
                    self.expand_to(path)
            if not self.document.has(select):
                select = ()
            selected = self.expand_to(select)
            self.tree.selection_set(selected)
            self.tree.focus(selected)
            self.tree.see(selected)
        finally:
            self.suspend = False
        self.show(selected)

    def mutate(self, action):
        if self.document is None:
            return
        before = len(self.document.undo)
        try:
            new_path = action()
        except ValueError as error:
            messagebox.showerror("JSON field", str(error), parent=self.winfo_toplevel())
            return
        if len(self.document.undo) == before and new_path == self.current_path():
            return
        self.rebuild(new_path)
        if len(self.document.undo) != before:
            self.on_change()

    def add_child(self):
        if self.commit() is None:
            return
        path = self.current_path()
        try:
            target = self.document.container_path(path)
        except ValueError as error:
            messagebox.showerror("JSON field", str(error), parent=self.winfo_toplevel())
            return
        value = self.document.get(target)
        if isinstance(value, dict):
            key = simpledialog.askstring("Add field", "Field name", parent=self.winfo_toplevel())
            if key is None:
                return
            self.mutate(lambda: self.document.add_field(path, key))
        elif isinstance(value, list):
            self.mutate(lambda: self.document.add_item(path))
        else:
            self.report("Select an object or list to add to it.")

    def duplicate(self):
        if self.commit() is None:
            return
        self.mutate(lambda: self.document.duplicate(self.current_path()))

    def remove(self):
        if self.document is None or self.commit() is None:
            return
        path = self.current_path()
        if not path:
            self.report("Select a field to remove.")
            return
        value = self.document.get(path)
        if isinstance(value, (dict, list)) and value:
            if not messagebox.askyesno(
                "Remove field", "Remove this field and everything inside it?",
                parent=self.winfo_toplevel(),
            ):
                return
        self.mutate(lambda: self.document.remove(path))

    def move(self, delta: int):
        if self.commit() is None:
            return
        self.mutate(lambda: self.document.move(self.current_path(), delta))

    def undo(self):
        if self.document is None:
            return
        if self.pending:
            self.pending = False
            if self.current_iid in self.paths:
                self.show(self.current_iid)
            return
        restored = self.document.restore()
        if restored is None:
            self.report("Nothing to undo.")
            return
        path = restored if self.document.has(restored) else ()
        self.rebuild(path)
        self.on_change()

    def find_next(self):
        if self.commit() is None:
            return
        query = self.find_var.get().strip().casefold()
        if not query:
            return
        matches = self.document.find(query)
        if not matches:
            self.report("No matching fields.")
            return
        self.find_at = (self.find_at + 1) % len(matches)
        self.rebuild(matches[self.find_at])
        self.report(f"Match {self.find_at + 1} of {len(matches)}.")
