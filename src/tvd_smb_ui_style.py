"""Native trusted SMB presentation, derived from web/css/tokens.css and ui.css.
Never handles credentials, connection targets, authentication, or transport.
Tk is intentionally an opaque material fallback rather than browser refraction.
"""
from tkinter import ttk
from PIL import Image, ImageDraw, ImageTk

LIGHT = dict(bg="#f2f5fc", panel="#ffffff", ink="#1b2233", dim="#4b5770",
             field="#e8edf7", disabled="#dbe2ef", border="#a9b6cc", hover="#e1e9f8",
             brand="#365cda", brand2="#7145d9", focus="#365cda")
DARK = dict(bg="#07080f", panel="#181c2a", ink="#f5f7fe", dim="#c1c9dc",
            field="#101522", disabled="#232c3b", border="#63718d", hover="#303a54",
            brand="#365cda", brand2="#7145d9", focus="#8eb0ff")

def palette(theme):
    return LIGHT if theme == "light" else DARK

def _image(parent, fill, border, second=None, radius=14, size=64):
    # Nine-slice rounded rectangle. Real native entries retain focus/IME/accessibility.
    # Shape is opaque over the panel and is not a claim of optical refraction.
    im=Image.new("RGBA",(size,size), palette(parent._tvd_smb_theme)["panel"])
    mask=Image.new("L",(size,size),0)
    ImageDraw.Draw(mask).rounded_rectangle((1,1,size-2,size-2),radius=radius,fill=255)
    if second:
        from PIL import ImageColor
        a,b=ImageColor.getrgb(fill),ImageColor.getrgb(second)
        grad=Image.new("RGBA",(size,size))
        draw=ImageDraw.Draw(grad)
        for x in range(size):
            color=tuple(round(a[i]+(b[i]-a[i])*x/(size-1)) for i in range(3))+(255,)
            draw.line((x,0,x,size),fill=color)
    else:
        grad=Image.new("RGBA",(size,size),fill)
    im.paste(grad,(0,0),mask)
    ImageDraw.Draw(im).rounded_rectangle((1,1,size-2,size-2),radius=radius,outline=border,width=2)
    return ImageTk.PhotoImage(im,master=parent)

def _trust_style(root, style, colors):
    """Keep ttk checkbox semantics and scale the entire hit target with DPI."""
    side = max(24, round(root.winfo_fpixels("18p")))
    gap = max(8, side // 3)

    def indicator(checked, edge):
        icon = Image.new("RGBA", (side + gap, side))
        pen = ImageDraw.Draw(icon)
        pen.rounded_rectangle(
            (1, 1, side - 2, side - 2), radius=side // 4,
            fill=colors["brand"] if checked else colors["field"],
            outline=edge, width=max(2, side // 14),
        )
        if checked:
            pen.line(
                [(side * 0.24, side * 0.51), (side * 0.43, side * 0.70),
                 (side * 0.77, side * 0.31)],
                fill="white", width=max(3, side // 8), joint="curve",
            )
        return ImageTk.PhotoImage(icon, master=root)

    off = indicator(False, colors["border"])
    hot = indicator(False, colors["focus"])
    on = indicator(True, colors["brand"])
    root._tvd_trust_images = (off, hot, on)
    style.element_create("TVD.Trust.indicator", "image", off,
                         ("selected", on), ("focus", hot), ("active", hot))
    name = "TVD.Trust.TCheckbutton"
    style.layout(name, [("Checkbutton.padding", {"sticky": "nsew", "children": [
        ("TVD.Trust.indicator", {"side": "left", "sticky": "w"}),
        ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
            ("Checkbutton.label", {"sticky": "w"}),
        ]}),
    ]})])
    inactive = "TVD.Inactive.TCheckbutton"
    style.layout(inactive, style.layout(name))
    style.configure(inactive, padding=(0, 3))
    style.configure(name, padding=(0, max(10, side // 3)), font=("Segoe UI", 11, "bold"))
    style.map(name, foreground=[("disabled", colors["dim"]), ("focus", colors["focus"])])


def install_native_style(root, theme="dark"):
    theme="light" if theme=="light" else "dark"
    root._tvd_smb_theme=theme
    p=palette(theme)
    root.configure(bg=p["panel"])
    st=ttk.Style(root)
    st.theme_use("clam")
    st.configure(".",font=("Segoe UI",11),background=p["panel"],foreground=p["ink"])
    for name in ("TFrame","TLabel","TCheckbutton","TCombobox","TButton","TEntry"):
        st.configure(name,background=p["panel"],foreground=p["ink"])
    st.configure("TLabel",wraplength=0)
    st.configure("TVD.Heading.TLabel",font=("Segoe UI",16,"bold"),foreground=p["ink"])
    st.configure("TVD.Note.TLabel",font=("Segoe UI",10),foreground=p["dim"])
    st.configure("TCheckbutton",foreground=p["ink"],background=p["panel"],padding=(0,5))
    st.map("TCheckbutton",foreground=[("disabled",p["dim"])],background=[("active",p["panel"])])
    for name in ("TEntry","TCombobox"):
        st.configure(name,fieldbackground=p["field"],foreground=p["ink"],insertcolor=p["ink"],
                     bordercolor=p["border"],lightcolor=p["border"],darkcolor=p["border"],
                     padding=(12,9),arrowsize=16)
        st.map(name,fieldbackground=[("disabled",p["disabled"]),("readonly",p["field"])],
               foreground=[("disabled",p["dim"]),("readonly",p["ink"])],
               bordercolor=[("focus",p["focus"])])
    root.option_add("*TCombobox*Listbox.background",p["field"])
    root.option_add("*TCombobox*Listbox.foreground",p["ink"])
    root.option_add("*TCombobox*Listbox.selectBackground",p["brand"])
    root.option_add("*TCombobox*Listbox.selectForeground","#ffffff")
    images={}
    def rounded(name,variants,radius=14):
        images[name]=[_image(root,*v,radius=radius) for v in variants]
        normal,hover,focused,disabled=images[name]
        st.element_create(name,"image",normal,("disabled",disabled),("focus",focused),
                          ("active",hover),border=(24,24,24,24),padding=(2,2,2,2),
                          width=32,height=32,sticky="nsew")
    rounded("TVD.Entry.field",[(p["field"],p["border"]),(p["field"],p["focus"]),
                                 (p["field"],p["focus"]),(p["disabled"],p["border"])])
    st.layout("TEntry",[("TVD.Entry.field",{"sticky":"nswe","children":[("Entry.padding",{"sticky":"nswe","children":[("Entry.textarea",{"sticky":"nswe"})]})]})])
    rounded("TVD.Button.border",[(p["field"],p["border"]),(p["hover"],p["focus"]),
                                  (p["hover"],p["focus"]),(p["disabled"],p["border"])],24)
    rounded("TVD.Primary.border",[(p["brand"],p["brand"],p["brand2"]),(p["brand2"],p["focus"]),
                                   (p["brand"],p["focus"],p["brand2"]),(p["disabled"],p["border"])],24)
    for name,border in [("TButton","TVD.Button.border"),("TVD.Primary.TButton","TVD.Primary.border")]:
        st.layout(name,[(border,{"sticky":"nswe","children":[("Button.padding",{"sticky":"nswe","children":[("Button.label",{"sticky":"nswe"})]})]})])
        st.configure(name,padding=(18,10),font=("Segoe UI",11),anchor="center",
                     foreground="#ffffff" if name.startswith("TVD.Primary") else p["ink"])
        st.map(name,foreground=[("disabled",p["dim"])])
    # Keep ImageTk references until this native dialog is destroyed.
    _trust_style(root, st, p)
    root._tvd_smb_style_images=images
    return st
