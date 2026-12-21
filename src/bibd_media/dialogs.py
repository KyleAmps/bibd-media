"""Consistent application titles for native dialogs."""

from tkinter import messagebox


APP_TITLE = "B.I.M.B.O."


def showerror(heading, message, **kwargs):
    return messagebox.showerror(APP_TITLE, "{}\n\n{}".format(heading, message), **kwargs)


def showinfo(heading, message, **kwargs):
    return messagebox.showinfo(APP_TITLE, "{}\n\n{}".format(heading, message), **kwargs)


def askyesno(heading, message, **kwargs):
    return messagebox.askyesno(APP_TITLE, "{}\n\n{}".format(heading, message), **kwargs)
