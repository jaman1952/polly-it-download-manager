"""Programmatic 2x supersampled anti-aliased icons using Pillow for Polly IT Download Manager."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageTk

from app_config import BASE_DIR, RESOURCE_DIR


class IconStore:
    """Generates and caches crisp anti-aliased Tk PhotoImage icons for toolbar, tree, and file types."""

    def __init__(self) -> None:
        self.toolbar: dict[str, ImageTk.PhotoImage] = {}
        self.toolbar_disabled: dict[str, ImageTk.PhotoImage] = {}
        self.small: dict[str, ImageTk.PhotoImage] = {}
        self.app_icon: ImageTk.PhotoImage | None = None
        self._build_all()

    def _new_canvas(self, size: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        return img, ImageDraw.Draw(img)

    def _downsample(self, img: Image.Image, target: int) -> Image.Image:
        return img.resize((target, target), Image.Resampling.LANCZOS)

    def _to_disabled(self, img: Image.Image) -> ImageTk.PhotoImage:
        gray = img.convert("LA").convert("RGBA")
        r, g, b, a = gray.split()
        a = a.point(lambda p: int(p * 0.40))
        return ImageTk.PhotoImage(Image.merge("RGBA", (r, g, b, a)))

    def _register_toolbar(self, name: str, hi_res_img: Image.Image) -> None:
        img = self._downsample(hi_res_img, 30)
        self.toolbar[name] = ImageTk.PhotoImage(img)
        self.toolbar_disabled[name] = self._to_disabled(img)

    def _build_all(self) -> None:
        self._build_app_icon()
        self._build_toolbar_icons()
        self._build_small_icons()

    def _build_app_icon(self) -> None:
        for base in (Path(RESOURCE_DIR), Path(BASE_DIR), Path(__file__).resolve().parent):
            cand = base / "app_icon.png"
            if cand.is_file():
                try:
                    loaded = Image.open(cand).convert("RGBA")
                    self.app_icon = ImageTk.PhotoImage(self._downsample(loaded, 32))
                    return
                except Exception:
                    pass
        img, d = self._new_canvas(64)
        d.ellipse([4, 4, 60, 60], fill="#159957", outline="#0E6B3D", width=4)
        d.ellipse([12, 8, 52, 32], fill="#22C55E")
        d.rounded_rectangle([26, 16, 38, 38], radius=3, fill="#FFFFFF")
        d.polygon([(18, 35), (46, 35), (32, 52)], fill="#FFFFFF")
        self.app_icon = ImageTk.PhotoImage(self._downsample(img, 32))

    def _build_toolbar_icons(self) -> None:
        s = 60  # 2x supersampled for razor-sharp edges

        # 1. Add URL (modern emerald rounded badge + white plus)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([6, 6, 54, 54], radius=14, fill="#16A34A", outline="#15803D", width=2)
        d.rounded_rectangle([26, 14, 34, 46], radius=3, fill="#FFFFFF")
        d.rounded_rectangle([14, 26, 46, 34], radius=3, fill="#FFFFFF")
        self._register_toolbar("add_url", img)

        # 2. Resume (emerald circle + downward arrow)
        img, d = self._new_canvas(s)
        d.ellipse([6, 6, 54, 54], fill="#DCFCE7", outline="#16A34A", width=4)
        d.rounded_rectangle([26, 15, 34, 32], radius=2, fill="#16A34A")
        d.polygon([(18, 30), (42, 30), (30, 45)], fill="#16A34A")
        self._register_toolbar("resume", img)

        # 3. Stop (crimson circle + stop square)
        img, d = self._new_canvas(s)
        d.ellipse([6, 6, 54, 54], fill="#FEE2E2", outline="#DC2626", width=4)
        d.rounded_rectangle([20, 20, 40, 40], radius=3, fill="#DC2626")
        self._register_toolbar("stop", img)

        # 4. Stop All (double pause/stop badge)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([8, 8, 52, 52], radius=10, fill="#FEE2E2", outline="#B91C1C", width=4)
        d.rounded_rectangle([18, 18, 27, 42], radius=2, fill="#B91C1C")
        d.rounded_rectangle([33, 18, 42, 42], radius=2, fill="#B91C1C")
        self._register_toolbar("stop_all", img)

        # 5. Delete (slate trash can)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([16, 18, 44, 52], radius=4, fill="#F1F5F9", outline="#475569", width=3)
        d.rounded_rectangle([12, 12, 48, 18], radius=2, fill="#64748B")
        d.rounded_rectangle([24, 6, 36, 12], radius=2, fill="#475569")
        d.line([(24, 24), (24, 46)], fill="#64748B", width=3)
        d.line([(30, 24), (30, 46)], fill="#64748B", width=3)
        d.line([(36, 24), (36, 46)], fill="#64748B", width=3)
        self._register_toolbar("delete", img)

        # 6. Delete Completed (rose trash + check)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([15, 18, 45, 52], radius=4, fill="#FFE4E6", outline="#E11D48", width=3)
        d.rounded_rectangle([11, 12, 49, 18], radius=2, fill="#FB7185")
        d.rounded_rectangle([24, 6, 36, 12], radius=2, fill="#E11D48")
        d.line([(22, 34), (28, 41), (39, 27)], fill="#E11D48", width=4)
        self._register_toolbar("delete_completed", img)

        # 7. Options (indigo gear)
        img, d = self._new_canvas(s)
        for pt in [(30, 6), (30, 54), (6, 30), (54, 30), (13, 13), (47, 47), (47, 13), (13, 47)]:
            x, y = pt
            d.ellipse([x - 5, y - 5, x + 5, y + 5], fill="#4F46E5")
        d.ellipse([12, 12, 48, 48], fill="#EEF2FF", outline="#4F46E5", width=6)
        d.ellipse([22, 22, 38, 38], fill="#FFFFFF", outline="#4F46E5", width=4)
        self._register_toolbar("options", img)

        # 8. Scheduler (violet clock)
        img, d = self._new_canvas(s)
        d.ellipse([6, 8, 54, 56], fill="#F3E8FF", outline="#7C3AED", width=4)
        d.line([(30, 32), (30, 18)], fill="#5B21B6", width=4)
        d.line([(30, 32), (42, 32)], fill="#5B21B6", width=4)
        d.ellipse([26, 28, 34, 36], fill="#5B21B6")
        self._register_toolbar("scheduler", img)

        # 9. Start Queue (stacked cards + green play)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([8, 10, 42, 44], radius=5, fill="#E0F2FE", outline="#0284C7", width=3)
        d.rounded_rectangle([16, 18, 50, 52], radius=5, fill="#FFFFFF", outline="#0284C7", width=3)
        d.polygon([(26, 26), (42, 35), (26, 44)], fill="#16A34A")
        self._register_toolbar("start_queue", img)

        # 10. Stop Queue (stacked cards + red stop)
        img, d = self._new_canvas(s)
        d.rounded_rectangle([8, 10, 42, 44], radius=5, fill="#FEE2E2", outline="#DC2626", width=3)
        d.rounded_rectangle([16, 18, 50, 52], radius=5, fill="#FFFFFF", outline="#DC2626", width=3)
        d.rounded_rectangle([26, 28, 40, 42], radius=2, fill="#DC2626")
        self._register_toolbar("stop_queue", img)

        # 11. Site Grabber (sky globe)
        img, d = self._new_canvas(s)
        d.ellipse([8, 8, 52, 52], fill="#E0F2FE", outline="#0284C7", width=4)
        d.ellipse([20, 8, 40, 52], outline="#0284C7", width=3)
        d.line([(8, 30), (52, 30)], fill="#0284C7", width=3)
        d.line([(12, 20), (48, 20)], fill="#0284C7", width=2)
        d.line([(12, 40), (48, 40)], fill="#0284C7", width=2)
        self._register_toolbar("grabber", img)

    def _build_small_icons(self) -> None:
        def folder_icon(color: str, outline: str) -> ImageTk.PhotoImage:
            img, d = self._new_canvas(32)
            d.polygon([(2, 8), (12, 8), (16, 12), (29, 12), (29, 26), (2, 26)], fill=color, outline=outline)
            return ImageTk.PhotoImage(self._downsample(img, 16))

        self.small["folder_all"] = folder_icon("#FACC15", "#CA8A04")
        self.small["folder_zip"] = folder_icon("#F59E0B", "#B45309")
        self.small["folder_doc"] = folder_icon("#60A5FA", "#2563EB")
        self.small["folder_music"] = folder_icon("#A78BFA", "#7C3AED")
        self.small["folder_prog"] = folder_icon("#34D399", "#059669")
        self.small["folder_video"] = folder_icon("#F472B6", "#DB2777")
        self.small["folder_general"] = folder_icon("#94A3B8", "#475569")
        self.small["folder_unfinished"] = folder_icon("#FB923C", "#EA580C")
        self.small["folder_finished"] = folder_icon("#4ADE80", "#16A34A")
        self.small["folder_queue"] = folder_icon("#38BDF8", "#0284C7")

        def file_badge(bg: str, fg: str) -> ImageTk.PhotoImage:
            img, d = self._new_canvas(32)
            d.rounded_rectangle([4, 2, 27, 29], radius=3, fill="#FFFFFF", outline="#94A3B8", width=2)
            d.rectangle([4, 2, 27, 12], fill=bg)
            d.line([(8, 18), (22, 18)], fill=fg, width=2)
            d.line([(8, 24), (18, 24)], fill=fg, width=2)
            return ImageTk.PhotoImage(self._downsample(img, 16))

        self.small["file_pdf"] = file_badge("#EF4444", "#B91C1C")
        self.small["file_zip"] = file_badge("#F59E0B", "#B45309")
        self.small["file_video"] = file_badge("#8B5CF6", "#6D28D9")
        self.small["file_music"] = file_badge("#06B6D4", "#0E7490")
        self.small["file_prog"] = file_badge("#10B981", "#047857")
        self.small["file_doc"] = file_badge("#3B82F6", "#1D4ED8")
        self.small["file_other"] = file_badge("#64748B", "#334155")
