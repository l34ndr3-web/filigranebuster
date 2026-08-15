#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gui.py — Interface graphique (Windows) de sélection de zone pour filigranebuster.

Même architecture que le Générateur de tokens (C:\\workspace\\generateur_tokens) :
fenêtre native pywebview hébergeant les assets HTML/CSS/JS de webui/, pilotée
par la classe GuiApp ci-dessous, exposée en tant que js_api. Python reste
l'unique source de vérité de l'état applicatif ; webui/app.js ne fait que
réagir aux snapshots poussés via window.evaluate_js(window.__render(...)).

remove_watermark.py (logique pure de détection/suppression) n'est pas modifié
par cette interface — seule cette couche graphique s'y ajoute, en import.
"""
import os
import sys
import json
import base64
import logging
import functools
import threading
import traceback
from pathlib import Path

import cv2
import webview

import remove_watermark as rw

APP_TITLE = "filigranebuster"


def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def _resource_dir():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", _app_dir())
    return os.path.dirname(os.path.abspath(__file__))


LOG_PATH = os.path.join(_app_dir(), "filigranebuster.log")
WEBUI_DIR = os.path.join(_resource_dir(), "webui")
WEBUI_INDEX = os.path.join(WEBUI_DIR, "index.html")

PREVIEW_MAX_SIDE = 1100  # côté max des images encodées en data URI envoyées au webview


class _FlushingFileHandler(logging.FileHandler):
    def emit(self, record):
        super().emit(record)
        self.flush()


def _setup_logging():
    logger = logging.getLogger("filigranebuster_gui")
    logger.setLevel(logging.DEBUG)
    handler = _FlushingFileHandler(LOG_PATH, mode="a", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    logger.info("=" * 60)
    logger.info("Démarrage. Python=%s frozen=%s", sys.version.split()[0], getattr(sys, "frozen", False))
    return logger


LOGGER = _setup_logging()


def _log_uncaught(exc_type, exc_value, exc_tb):
    text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    LOGGER.critical("ERREUR NON GÉRÉE (thread principal) :\n%s", text)


def _log_uncaught_thread(args):
    text = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
    LOGGER.critical("ERREUR NON GÉRÉE (thread %s) :\n%s", args.thread.name if args.thread else "?", text)


sys.excepthook = _log_uncaught
threading.excepthook = _log_uncaught_thread


def api_method(fn):
    """Enveloppe chaque méthode exposée à JS : toute exception est journalisée
    (sinon invisible en mode fenêtré sans console) et signalée à l'interface
    via un toast, puis re-levée pour que la promesse JS soit rejetée."""
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        try:
            return fn(self, *args, **kwargs)
        except Exception as exc:
            LOGGER.exception("Erreur dans GuiApp.%s", fn.__name__)
            self._push_toast(f"Erreur : {exc}")
            raise
    return wrapper


def encode_data_uri(img_bgr, max_side=None):
    if max_side and max(img_bgr.shape[:2]) > max_side:
        scale = max_side / max(img_bgr.shape[:2])
        img_bgr = cv2.resize(img_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise RuntimeError("échec d'encodage JPEG pour l'aperçu")
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


DEFAULT_PARAMS = {
    "colorMin": 180,
    "colorMax": 250,
    "inpaintRadius": 4,
    "inpaintMethod": "telea",
}


class GuiApp:
    """Source de vérité de l'état applicatif + surface exposée à webui/app.js
    (js_api). Toute méthode publique (sans préfixe _) est appelable depuis JS
    via window.pywebview.api.<nom>."""

    def __init__(self):
        self._window = None  # rempli après webview.create_window()

        self.input_dir: Path | None = None
        self.output_dir: Path | None = None
        self.paths: list[Path] = []
        self.index = 0
        # Rectangle par image (chemin -> (x,y,w,h) en pixels ORIGINAUX, ou None
        # si explicitement effacé pour cette image). Une image jamais visitée
        # n'a pas d'entrée ici : voir _rect_for(), qui la fait alors hériter de
        # self.last_rect (le dernier rectangle confirmé) comme point de départ
        # pratique — sans quoi passer à l'image suivante repartirait toujours
        # de zéro alors que le filigrane est presque toujours au même endroit.
        self.rects: dict[Path, tuple | None] = {}
        self.last_rect = None
        self.mode = "rect"  # "rect" (zone exacte) ou "auto" (détection ; la zone sert alors de région de recherche)
        self.params = dict(DEFAULT_PARAMS)
        self.skipped: set[Path] = set()  # images marquées "ne pas traiter" : exclues du lot

        self.running = False
        self.progress_done = 0
        self.progress_total = 0
        self.last_result = None  # {"okCount", "outDir"}

    # ------------------------------------------------------------ push (Python -> JS)
    def _push_state(self):
        if not self._window:
            return
        try:
            self._window.evaluate_js("window.__render(" + json.dumps(self._state_snapshot()) + ")")
        except Exception:
            LOGGER.exception("Échec de mise à jour de l'interface (état).")

    def _push_toast(self, message):
        if not self._window:
            LOGGER.info("(toast avant démarrage de la fenêtre) %s", message)
            return
        try:
            self._window.evaluate_js("window.__toast(" + json.dumps(message) + ")")
        except Exception:
            LOGGER.exception("Échec d'affichage du toast : %s", message)

    def _push_preview(self, payload):
        if not self._window:
            return
        try:
            self._window.evaluate_js("window.__setPreview(" + json.dumps(payload) + ")")
        except Exception:
            LOGGER.exception("Échec d'envoi de l'aperçu.")

    def _current_path(self):
        if not self.paths:
            return None
        return self.paths[self.index]

    def _rect_for(self, path):
        if path in self.rects:
            return self.rects[path]  # peut être None : effacé explicitement pour cette image
        return self.last_rect  # jamais visitée -> hérite du dernier rectangle confirmé

    def _state_snapshot(self):
        cur = None
        p = self._current_path()
        if p is not None:
            img = rw.load_bgr(p)
            if img is not None:
                h, w = img.shape[:2]
                cur = {
                    "fileName": p.name,
                    "index": self.index,
                    "count": len(self.paths),
                    "naturalW": w,
                    "naturalH": h,
                    "dataUri": encode_data_uri(img, PREVIEW_MAX_SIDE),
                    "skipped": p in self.skipped,
                }
        return {
            "inputDir": str(self.input_dir) if self.input_dir else None,
            "outputDir": str(self.output_dir) if self.output_dir else None,
            "fileCount": len(self.paths),
            "skippedCount": len(self.skipped),
            "current": cur,
            "rect": list(self._rect_for(p)) if p is not None and self._rect_for(p) else None,
            "mode": self.mode,
            "params": self.params,
            "running": self.running,
            "progressDone": self.progress_done,
            "progressTotal": self.progress_total,
            "lastResult": self.last_result,
        }

    # ------------------------------------------------------------ dossiers
    def _load_input_dir(self, path: Path):
        self.input_dir = path
        self.paths = rw.find_images(self.input_dir)
        self.index = 0
        self.rects = {}
        self.last_rect = None
        self.skipped = set()
        self.last_result = None
        if not self.paths:
            self._push_toast("Aucune image trouvée dans ce dossier.")
        LOGGER.info("Dossier source : %s (%d image(s))", self.input_dir, len(self.paths))

    @api_method
    def pick_input_dir(self):
        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not result:
            return self._state_snapshot()
        self._load_input_dir(Path(result[0]))
        self._push_state()
        return self._state_snapshot()

    @api_method
    def set_input_dir(self, path):
        path = path.strip().strip('"')
        p = Path(path)
        if not path or not p.is_dir():
            self._push_toast(f"Dossier introuvable : {path}")
            return self._state_snapshot()
        self._load_input_dir(p)
        self._push_state()
        return self._state_snapshot()

    @api_method
    def pick_output_dir(self):
        result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not result:
            return self._state_snapshot()
        self.output_dir = Path(result[0])
        LOGGER.info("Dossier de sortie : %s", self.output_dir)
        self._push_state()
        return self._state_snapshot()

    @api_method
    def set_output_dir(self, path):
        # Contrairement au dossier source, la sortie n'a pas besoin d'exister
        # déjà : run_batch() la crée (mkdir parents=True) au lancement.
        path = path.strip().strip('"')
        if not path:
            return self._state_snapshot()
        self.output_dir = Path(path)
        LOGGER.info("Dossier de sortie : %s", self.output_dir)
        self._push_state()
        return self._state_snapshot()

    @api_method
    def open_output_dir(self):
        if self.output_dir and self.output_dir.is_dir():
            os.startfile(str(self.output_dir))  # nosec: chemin choisi par l'utilisateur via dialogue natif

    # ------------------------------------------------------------ navigation
    @api_method
    def go_to(self, index):
        if not self.paths:
            return self._state_snapshot()
        self.index = max(0, min(len(self.paths) - 1, int(index)))
        self._push_state()
        return self._state_snapshot()

    # ------------------------------------------------------------ sélection de zone
    @api_method
    def set_rect(self, x, y, w, h):
        r = (int(x), int(y), int(w), int(h))
        p = self._current_path()
        if p is not None:
            self.rects[p] = r
        self.last_rect = r
        return {"ok": True}

    @api_method
    def clear_rect(self):
        p = self._current_path()
        if p is not None:
            self.rects[p] = None  # effacé explicitement : ne doit plus hériter de last_rect
        return {"ok": True}

    @api_method
    def toggle_skip(self):
        p = self._current_path()
        if p is None:
            return {"ok": True}
        if p in self.skipped:
            self.skipped.discard(p)
        else:
            self.skipped.add(p)
        return {"ok": True}

    @api_method
    def set_mode(self, mode):
        if mode not in ("rect", "auto"):
            raise ValueError(f"mode inconnu : {mode}")
        self.mode = mode
        return {"ok": True}

    @api_method
    def set_params(self, params):
        for key in DEFAULT_PARAMS:
            if key in params:
                self.params[key] = params[key]
        return {"ok": True}

    # ------------------------------------------------------------ calcul du masque (partagé aperçu / lot)
    def _compute_mask(self, img, path):
        h, w = img.shape[:2]
        rect = self._rect_for(path)
        if self.mode == "rect":
            if not rect:
                return None
            return rw.rect_mask((h, w), rect)
        mask = rw.detect_mask_color(
            img,
            int(self.params["colorMin"]),
            int(self.params["colorMax"]),
            5,
            rect,  # la zone dessinée restreint la recherche automatique
        )
        return rw.fill_bounding_boxes(mask, 15, 40, 0.12)

    # ------------------------------------------------------------ aperçu instantané
    @api_method
    def update_preview(self):
        p = self._current_path()
        if p is None:
            return
        img = rw.load_bgr(p)
        if img is None:
            self._push_toast(f"Image illisible : {p.name}")
            return
        mask = self._compute_mask(img, p)
        pixels = int(cv2.countNonZero(mask)) if mask is not None else 0
        if pixels == 0:
            self._push_preview({"afterUri": None, "pixels": 0})
            return
        cleaned = rw.inpaint(img, mask, int(self.params["inpaintRadius"]), self.params["inpaintMethod"])
        self._push_preview({"afterUri": encode_data_uri(cleaned, PREVIEW_MAX_SIDE), "pixels": pixels})

    # ------------------------------------------------------------ traitement du lot
    @api_method
    def run_batch(self):
        if self.running:
            return {"ok": False}
        if not self.input_dir or not self.paths:
            raise ValueError("Choisissez d'abord un dossier source contenant des images.")
        if not self.output_dir:
            raise ValueError("Choisissez un dossier de sortie.")
        active_paths = [p for p in self.paths if p not in self.skipped]
        if not active_paths:
            raise ValueError("Toutes les images sont ignorées — réactivez-en au moins une.")
        if self.mode == "rect" and not any(self._rect_for(p) for p in active_paths):
            raise ValueError("Dessinez d'abord une zone sur l'image, ou passez en détection automatique.")

        self.running = True
        self.progress_done = 0
        self.progress_total = len(self.paths)
        self.last_result = None
        self._push_state()
        threading.Thread(target=self._run_batch_worker, daemon=True).start()
        return {"ok": True}

    def _run_batch_worker(self):
        out_dir = self.output_dir
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            ok_count = 0
            skip_count = 0
            for i, p in enumerate(self.paths):
                if p in self.skipped:
                    skip_count += 1
                    self.progress_done = i + 1
                    self._push_state()
                    continue
                try:
                    img = rw.load_bgr(p)
                    if img is None:
                        continue
                    mask = self._compute_mask(img, p)
                    if mask is not None and cv2.countNonZero(mask) > 0:
                        out = rw.inpaint(img, mask, int(self.params["inpaintRadius"]), self.params["inpaintMethod"])
                    else:
                        out = img
                    rw.save_bgr(out_dir / p.name, out)
                    ok_count += 1
                except Exception:
                    LOGGER.exception("Échec sur %s", p)
                self.progress_done = i + 1
                self._push_state()
            self.last_result = {
                "okCount": ok_count, "skipCount": skip_count, "total": len(self.paths), "outDir": str(out_dir),
            }
            LOGGER.info(
                "Lot terminé : %d traitée(s), %d ignorée(s) sur %d -> %s",
                ok_count, skip_count, len(self.paths), out_dir,
            )
        except Exception:
            LOGGER.exception("Échec du traitement du lot")
            self._push_toast("Le traitement du lot a échoué — voir filigranebuster.log.")
        finally:
            self.running = False
            self._push_state()

    # ------------------------------------------------------------ démarrage
    def _on_loaded(self):
        self._push_state()


def main():
    try:
        app = GuiApp()
        window = webview.create_window(
            APP_TITLE,
            url=WEBUI_INDEX,
            js_api=app,
            width=1180,
            height=780,
            min_size=(880, 560),
            background_color="#161826",
        )
        app._window = window
        # window.events.loaded se déclenche SUR le thread de la fenêtre : un
        # appel synchrone à evaluate_js depuis là provoquerait un blocage
        # mutuel (bug connu pywebview/r0x0r#528) — d'où le thread séparé.
        window.events.loaded += lambda: threading.Thread(target=app._on_loaded, daemon=True).start()
        webview.start(debug=False)
        LOGGER.info("Fermeture normale de l'application.")
    except Exception:
        LOGGER.exception("Échec fatal au démarrage")
        raise


if __name__ == "__main__":
    main()
