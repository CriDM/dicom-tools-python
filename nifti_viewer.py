#!/usr/bin/env python3
"""
nifti_viewer.py
───────────────
Visualizzatore interattivo 3D Multi-Planare (MPR) per volumi NIfTI (.nii, .nii.gz) e DICOM.
Progettato specificamente per TC cardiache, cubi croppati e maschere di segmentazione.

Caratteristiche:
- Vista ortogonale sincronizzata 3-piani: Assiale, Coronale, Sagittale con mirino 3D.
- Navigazione a scorrimento tramite mouse wheel su qualsiasi pannello, slider o click diretto.
- Windowing Hounsfield (Presets cardiaci: Cuore/Tessuti Molli, Angio-TC, Polmone, Ossa).
- Regolazione interattiva luminosità/contrasto trascinando con il tasto destro del mouse.
- Sovrapposizione trasparente (alpha-blending) della maschera di segmentazione cardiaca.
- Ispezione puntuale del voxel: coordinate anatomiche (mm) e valore HU in tempo reale.
- Apertura tramite interfaccia grafica o linea di comando.

Uso:
    python nifti_viewer.py                            # Apre finestra di dialogo per scegliere il file
    python nifti_viewer.py cuore_croppato.nii.gz      # Apre direttamente il volume
    python nifti_viewer.py ct.nii.gz -m mask.nii.gz   # Apre volume con maschera sovrapposta
"""

import sys
import os
import argparse
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
import nibabel as nib
import matplotlib

# Se un modulo (es. TotalSegmentator/nnUNet) ha impostato 'Agg', forziamo il backend interattivo
if matplotlib.get_backend().lower() == "agg":
    for gui_backend in ["macosx", "TkAgg", "QtAgg"]:
        try:
            matplotlib.use(gui_backend, force=True)
            break
        except Exception:
            pass

import matplotlib.pyplot as plt
from matplotlib.widgets import Slider, Button, CheckButtons
from matplotlib.colors import ListedColormap

# Preset per TC toracica / cardiaca in Unità Hounsfield (HU)
WINDOW_PRESETS = {
    "Cuore (Tessuti Molli)": {"level": 40, "width": 350},
    "Angio CCTA (Vasi/Contrasto)": {"level": 150, "width": 600},
    "Polmone": {"level": -600, "width": 1500},
    "Ossa / Calcio": {"level": 400, "width": 1800},
    "Full Dynamic Range": {"level": 0, "width": 2000}
}


class NiftiViewerMPR:
    def __init__(
        self,
        image_path: str,
        mask_path: Optional[str] = None
    ):
        self.image_path = Path(image_path)
        self.mask_path = Path(mask_path) if mask_path else None

        # Carica volume principale
        self.nii = nib.load(str(self.image_path))
        self.volume = self.nii.get_fdata().astype(np.float32)
        self.affine = self.nii.affine
        self.voxel_sizes = self.nii.header.get_zooms()[:3]
        self.shape = self.volume.shape  # (Nx, Ny, Nz)

        # Carica maschera opzionale
        self.mask = None
        if self.mask_path and self.mask_path.exists():
            mask_nii = nib.load(str(self.mask_path))
            self.mask = (mask_nii.get_fdata() > 0).astype(np.uint8)
            if self.mask.shape != self.shape:
                print(f"[Warning] Shape maschera {self.mask.shape} diversa dal volume {self.shape}!")
                self.mask = None

        # Coordinate correnti del mirino 3D (X, Y, Z)
        self.curr_x = self.shape[0] // 2
        self.curr_y = self.shape[1] // 2
        self.curr_z = self.shape[2] // 2

        # Window / Level iniziale
        p2, p98 = np.percentile(self.volume, [2, 98])
        initial_preset = WINDOW_PRESETS["Cuore (Tessuti Molli)"]
        self.window_level = float(initial_preset["level"])
        self.window_width = float(initial_preset["width"])
        self.mask_alpha = 0.45
        self.show_mask = self.mask is not None
        self.show_crosshair = True

        # Stato trascinamento mouse per Window/Level
        self.drag_state = {"dragging": False, "x": 0, "y": 0, "orig_w": 0, "orig_l": 0}

        self._setup_gui()

    def _setup_gui(self):
        # Configura finestra Matplotlib
        self.fig = plt.figure(figsize=(14, 9), facecolor="#1e1e24")
        self.fig.canvas.manager.set_window_title(f"Visualizzatore TC Cardiaca 3D — {self.image_path.name}")

        # Griglia di layout:
        # Riga 0: 3 Viste ortogonali (Assiale, Coronale, Sagittale)
        # Riga 1: Controlli, slider e preset
        gs_top = self.fig.add_gridspec(nrows=1, ncols=3, left=0.04, right=0.96, top=0.92, bottom=0.32, wspace=0.15)
        
        self.ax_axial = self.fig.add_subplot(gs_top[0, 0])
        self.ax_coronal = self.fig.add_subplot(gs_top[0, 1])
        self.ax_sagittal = self.fig.add_subplot(gs_top[0, 2])

        for ax in [self.ax_axial, self.ax_coronal, self.ax_sagittal]:
            ax.set_facecolor("black")
            ax.tick_params(colors="gray", labelsize=8)

        # Configurazione Colormap per Maschera (Rosso semitrasparente brillante)
        self.mask_cmap = ListedColormap([(0, 0, 0, 0), (1.0, 0.15, 0.2, 0.85)])

        # Immagini di base
        vmin = self.window_level - self.window_width / 2.0
        vmax = self.window_level + self.window_width / 2.0

        # Viste orientate anatomicamente corrette
        # In NIfTI: shape = (X: Sinistra-Destra, Y: Anteriore-Posteriore, Z: Inferiore-Superiore)
        # Assiale: slice fissa Z -> visualizza [Y, X]
        self.im_ax = self.ax_axial.imshow(
            np.rot90(self.volume[:, :, self.curr_z]),
            cmap="gray", vmin=vmin, vmax=vmax, aspect=self.voxel_sizes[1]/self.voxel_sizes[0]
        )
        # Coronale: slice fissa Y -> visualizza [Z, X]
        self.im_cor = self.ax_coronal.imshow(
            np.rot90(self.volume[:, self.curr_y, :]),
            cmap="gray", vmin=vmin, vmax=vmax, aspect=self.voxel_sizes[2]/self.voxel_sizes[0]
        )
        # Sagittale: slice fissa X -> visualizza [Z, Y]
        self.im_sag = self.ax_sagittal.imshow(
            np.rot90(self.volume[self.curr_x, :, :]),
            cmap="gray", vmin=vmin, vmax=vmax, aspect=self.voxel_sizes[2]/self.voxel_sizes[1]
        )

        # Immagini maschera sovrapposta
        if self.mask is not None:
            self.mask_ax = self.ax_axial.imshow(
                np.rot90(self.mask[:, :, self.curr_z]),
                cmap=self.mask_cmap, alpha=self.mask_alpha if self.show_mask else 0.0,
                interpolation="nearest", aspect=self.voxel_sizes[1]/self.voxel_sizes[0]
            )
            self.mask_cor = self.ax_coronal.imshow(
                np.rot90(self.mask[:, self.curr_y, :]),
                cmap=self.mask_cmap, alpha=self.mask_alpha if self.show_mask else 0.0,
                interpolation="nearest", aspect=self.voxel_sizes[2]/self.voxel_sizes[0]
            )
            self.mask_sag = self.ax_sagittal.imshow(
                np.rot90(self.mask[self.curr_x, :, :]),
                cmap=self.mask_cmap, alpha=self.mask_alpha if self.show_mask else 0.0,
                interpolation="nearest", aspect=self.voxel_sizes[2]/self.voxel_sizes[1]
            )
        else:
            self.mask_ax = self.mask_cor = self.mask_sag = None

        # Linee mirino (crosshair)
        self.cross_ax_h = self.ax_axial.axhline(0, color="#00ffcc", lw=0.8, alpha=0.6)
        self.cross_ax_v = self.ax_axial.axvline(0, color="#00ffcc", lw=0.8, alpha=0.6)

        self.cross_cor_h = self.ax_coronal.axhline(0, color="#00ffcc", lw=0.8, alpha=0.6)
        self.cross_cor_v = self.ax_coronal.axvline(0, color="#00ffcc", lw=0.8, alpha=0.6)

        self.cross_sag_h = self.ax_sagittal.axhline(0, color="#00ffcc", lw=0.8, alpha=0.6)
        self.cross_sag_v = self.ax_sagittal.axvline(0, color="#00ffcc", lw=0.8, alpha=0.6)

        # Titoli pannelli
        self.ax_axial.set_title("Assiale (Z)", color="white", fontsize=11, fontweight="bold", pad=8)
        self.ax_coronal.set_title("Coronale (Y)", color="white", fontsize=11, fontweight="bold", pad=8)
        self.ax_sagittal.set_title("Sagittale (X)", color="white", fontsize=11, fontweight="bold", pad=8)

        # ── Pannello inferiore controlli e slider ──
        # Slider per fette
        slider_color = "#3a3a46"
        accent_color = "#3b82f6"

        ax_sl_z = self.fig.add_axes([0.08, 0.22, 0.23, 0.02], facecolor=slider_color)
        self.slider_z = Slider(ax_sl_z, "Z (Assiale)", 0, self.shape[2] - 1, valinit=self.curr_z, valstep=1, color=accent_color)
        self.slider_z.label.set_color("white")
        self.slider_z.valtext.set_color("white")

        ax_sl_y = self.fig.add_axes([0.39, 0.22, 0.23, 0.02], facecolor=slider_color)
        self.slider_y = Slider(ax_sl_y, "Y (Coronale)", 0, self.shape[1] - 1, valinit=self.curr_y, valstep=1, color=accent_color)
        self.slider_y.label.set_color("white")
        self.slider_y.valtext.set_color("white")

        ax_sl_x = self.fig.add_axes([0.70, 0.22, 0.23, 0.02], facecolor=slider_color)
        self.slider_x = Slider(ax_sl_x, "X (Sagittale)", 0, self.shape[0] - 1, valinit=self.curr_x, valstep=1, color=accent_color)
        self.slider_x.label.set_color("white")
        self.slider_x.valtext.set_color("white")

        self.slider_z.on_changed(lambda val: self._set_z(int(val)))
        self.slider_y.on_changed(lambda val: self._set_y(int(val)))
        self.slider_x.on_changed(lambda val: self._set_x(int(val)))

        # Slider per Window Width e Level
        ax_sl_lvl = self.fig.add_axes([0.15, 0.15, 0.25, 0.02], facecolor=slider_color)
        self.slider_level = Slider(ax_sl_lvl, "Level (L)", -1000, 1500, valinit=self.window_level, color="#10b981")
        self.slider_level.label.set_color("white")
        self.slider_level.valtext.set_color("white")

        ax_sl_w = self.fig.add_axes([0.55, 0.15, 0.25, 0.02], facecolor=slider_color)
        self.slider_width = Slider(ax_sl_w, "Width (W)", 20, 3000, valinit=self.window_width, color="#10b981")
        self.slider_width.label.set_color("white")
        self.slider_width.valtext.set_color("white")

        self.slider_level.on_changed(self._on_window_slider)
        self.slider_width.on_changed(self._on_window_slider)

        # Slider per Trasparenza Maschera (se presente)
        if self.mask is not None:
            ax_sl_alpha = self.fig.add_axes([0.86, 0.15, 0.08, 0.02], facecolor=slider_color)
            self.slider_alpha = Slider(ax_sl_alpha, "Mask α", 0.0, 1.0, valinit=self.mask_alpha, color="#ef4444")
            self.slider_alpha.label.set_color("white")
            self.slider_alpha.valtext.set_color("white")
            self.slider_alpha.on_changed(self._on_alpha_slider)

        # Pulsanti Preset Windowing
        btn_w, btn_h = 0.12, 0.03
        presets_list = [
            ("Cuore (40/350)", 40, 350),
            ("Angio TC (150/600)", 150, 600),
            ("Polmone (-600/1500)", -600, 1500),
            ("Ossa (400/1800)", 400, 1800),
            ("Auto Range", None, None),
        ]
        self.preset_buttons = []
        for i, (name, lvl, w) in enumerate(presets_list):
            bx = 0.08 + i * 0.155
            ax_btn = self.fig.add_axes([bx, 0.08, btn_w, btn_h])
            btn = Button(ax_btn, name, color="#2d2d3a", hovercolor="#4b5563")
            btn.label.set_color("white")
            btn.label.set_fontsize(8.5)
            # Closure corretto con default args
            btn.on_clicked(lambda event, l=lvl, width=w: self.apply_window_preset(l, width))
            self.preset_buttons.append(btn)

        # Pulsante Toggle Maschera e Toggle Mirino
        if self.mask is not None:
            ax_tgl_mask = self.fig.add_axes([0.86, 0.08, 0.08, btn_h])
            self.btn_mask = Button(ax_tgl_mask, "Maschera ON/OFF", color="#3b3b4f", hovercolor="#555577")
            self.btn_mask.label.set_color("white")
            self.btn_mask.label.set_fontsize(7.5)
            self.btn_mask.on_clicked(self._toggle_mask)

        # Info Box (Coordinate voxel, HU, Spacing)
        self.txt_info = self.fig.text(
            0.05, 0.02,
            self._get_info_text(),
            color="#9ca3af", fontsize=9, family="monospace"
        )

        # Istruzioni d'uso rapide in alto
        self.fig.text(
            0.5, 0.96,
            "Rotella mouse: Scroll fette | Click: Riposiziona mirino 3D | Drag DX mouse: Window/Level | Tasti 1-4: Preset",
            color="#cbd5e1", fontsize=9, ha="center"
        )

        # Connessione eventi
        self.fig.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.fig.canvas.mpl_connect("button_press_event", self._on_button_press)
        self.fig.canvas.mpl_connect("button_release_event", self._on_button_release)
        self.fig.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.fig.canvas.mpl_connect("key_press_event", self._on_key)

        self._update_all_views()

    def _get_info_text(self) -> str:
        val = self.volume[self.curr_x, self.curr_y, self.curr_z]
        # Coordinate fisiche in mm via matrice affine
        coords_voxel = np.array([self.curr_x, self.curr_y, self.curr_z, 1.0])
        coords_world = self.affine @ coords_voxel
        mask_status = ""
        if self.mask is not None:
            m_val = self.mask[self.curr_x, self.curr_y, self.curr_z]
            mask_status = f" | Maschera: {'CUORE' if m_val > 0 else 'Sfondo'}"

        return (
            f"Voxel: [{self.curr_x}, {self.curr_y}, {self.curr_z}] | "
            f"Coord Mondo: ({coords_world[0]:.1f}, {coords_world[1]:.1f}, {coords_world[2]:.1f}) mm | "
            f"Densità: {val:6.1f} HU | "
            f"W: {self.window_width:.0f} L: {self.window_level:.0f} | "
            f"Dim: {self.shape}{mask_status}"
        )

    def _set_z(self, z: int):
        self.curr_z = max(0, min(self.shape[2] - 1, z))
        self._update_axial()
        self._update_crosshairs()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _set_y(self, y: int):
        self.curr_y = max(0, min(self.shape[1] - 1, y))
        self._update_coronal()
        self._update_crosshairs()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _set_x(self, x: int):
        self.curr_x = max(0, min(self.shape[0] - 1, x))
        self._update_sagittal()
        self._update_crosshairs()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _update_axial(self):
        slice_data = np.rot90(self.volume[:, :, self.curr_z])
        self.im_ax.set_data(slice_data)
        if self.mask_ax and self.mask is not None:
            self.mask_ax.set_data(np.rot90(self.mask[:, :, self.curr_z]))

    def _update_coronal(self):
        slice_data = np.rot90(self.volume[:, self.curr_y, :])
        self.im_cor.set_data(slice_data)
        if self.mask_cor and self.mask is not None:
            self.mask_cor.set_data(np.rot90(self.mask[:, self.curr_y, :]))

    def _update_sagittal(self):
        slice_data = np.rot90(self.volume[self.curr_x, :, :])
        self.im_sag.set_data(slice_data)
        if self.mask_sag and self.mask is not None:
            self.mask_sag.set_data(np.rot90(self.mask[self.curr_x, :, :]))

    def _update_crosshairs(self):
        # Con np.rot90:
        # Assiale: Y diventa asse orizzontale invertito o trasposto
        # rot90 ruota di 90 gradi in senso antiorario: (H, W) = (shape[0], shape[1])
        # x_rot = shape[1] - 1 - y, y_rot = x
        ax_x = self.curr_y
        ax_y = self.shape[0] - 1 - self.curr_x
        self.cross_ax_v.set_xdata([ax_x, ax_x])
        self.cross_ax_h.set_ydata([ax_y, ax_y])

        cor_x = self.curr_z
        cor_y = self.shape[0] - 1 - self.curr_x
        self.cross_cor_v.set_xdata([cor_x, cor_x])
        self.cross_cor_h.set_ydata([cor_y, cor_y])

        sag_x = self.curr_z
        sag_y = self.shape[1] - 1 - self.curr_y
        self.cross_sag_v.set_xdata([sag_x, sag_x])
        self.cross_sag_h.set_ydata([sag_y, sag_y])

    def _update_clim(self):
        vmin = self.window_level - self.window_width / 2.0
        vmax = self.window_level + self.window_width / 2.0
        self.im_ax.set_clim(vmin, vmax)
        self.im_cor.set_clim(vmin, vmax)
        self.im_sag.set_clim(vmin, vmax)

    def _update_info(self):
        self.txt_info.set_text(self._get_info_text())

    def _update_all_views(self):
        self._update_axial()
        self._update_coronal()
        self._update_sagittal()
        self._update_clim()
        self._update_crosshairs()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _on_window_slider(self, val):
        self.window_level = self.slider_level.val
        self.window_width = self.slider_width.val
        self._update_clim()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _on_alpha_slider(self, val):
        self.mask_alpha = float(val)
        alpha = self.mask_alpha if self.show_mask else 0.0
        if self.mask_ax:
            self.mask_ax.set_alpha(alpha)
            self.mask_cor.set_alpha(alpha)
            self.mask_sag.set_alpha(alpha)
            self.fig.canvas.draw_idle()

    def _toggle_mask(self, event=None):
        self.show_mask = not self.show_mask
        alpha = self.mask_alpha if self.show_mask else 0.0
        if self.mask_ax:
            self.mask_ax.set_alpha(alpha)
            self.mask_cor.set_alpha(alpha)
            self.mask_sag.set_alpha(alpha)
            self.fig.canvas.draw_idle()

    def apply_window_preset(self, level: Optional[float], width: Optional[float]):
        if level is None or width is None:
            # Auto Range
            p1, p99 = np.percentile(self.volume, [1, 99])
            level = float((p1 + p99) / 2.0)
            width = float(max(10.0, p99 - p1))

        self.window_level = float(level)
        self.window_width = float(width)

        self.slider_level.eventson = False
        self.slider_width.eventson = False
        self.slider_level.set_val(self.window_level)
        self.slider_width.set_val(self.window_width)
        self.slider_level.eventson = True
        self.slider_width.eventson = True

        self._update_clim()
        self._update_info()
        self.fig.canvas.draw_idle()

    def _on_scroll(self, event):
        if event.inaxes == self.ax_axial:
            step = 1 if event.button == "up" else -1
            new_z = max(0, min(self.shape[2] - 1, self.curr_z + step))
            self.slider_z.set_val(new_z)
        elif event.inaxes == self.ax_coronal:
            step = 1 if event.button == "up" else -1
            new_y = max(0, min(self.shape[1] - 1, self.curr_y + step))
            self.slider_y.set_val(new_y)
        elif event.inaxes == self.ax_sagittal:
            step = 1 if event.button == "up" else -1
            new_x = max(0, min(self.shape[0] - 1, self.curr_x + step))
            self.slider_x.set_val(new_x)

    def _on_button_press(self, event):
        if event.inaxes in [self.ax_axial, self.ax_coronal, self.ax_sagittal]:
            # Tasto sinistro: ripuntamento del mirino 3D
            if event.button == 1 and event.xdata is not None and event.ydata is not None:
                x_d, y_d = int(round(event.xdata)), int(round(event.ydata))
                if event.inaxes == self.ax_axial:
                    # x_rot = y, y_rot = shape[0]-1 - x
                    new_y = max(0, min(self.shape[1] - 1, x_d))
                    new_x = max(0, min(self.shape[0] - 1, self.shape[0] - 1 - y_d))
                    self.slider_x.set_val(new_x)
                    self.slider_y.set_val(new_y)
                elif event.inaxes == self.ax_coronal:
                    new_z = max(0, min(self.shape[2] - 1, x_d))
                    new_x = max(0, min(self.shape[0] - 1, self.shape[0] - 1 - y_d))
                    self.slider_x.set_val(new_x)
                    self.slider_z.set_val(new_z)
                elif event.inaxes == self.ax_sagittal:
                    new_z = max(0, min(self.shape[2] - 1, x_d))
                    new_y = max(0, min(self.shape[1] - 1, self.shape[1] - 1 - y_d))
                    self.slider_y.set_val(new_y)
                    self.slider_z.set_val(new_z)

            # Tasto destro (o medio): inizio trascinamento Window/Level
            elif event.button in [2, 3]:
                self.drag_state["dragging"] = True
                self.drag_state["x"] = event.x
                self.drag_state["y"] = event.y
                self.drag_state["orig_w"] = self.window_width
                self.drag_state["orig_l"] = self.window_level

    def _on_button_release(self, event):
        self.drag_state["dragging"] = False

    def _on_motion(self, event):
        # Trascina Window/Level
        if self.drag_state["dragging"] and event.x is not None and event.y is not None:
            dx = event.x - self.drag_state["x"]
            dy = event.y - self.drag_state["y"]
            new_w = max(10.0, self.drag_state["orig_w"] + dx * 3.0)
            new_l = self.drag_state["orig_l"] - dy * 2.5
            self.window_width = new_w
            self.window_level = new_l

            self.slider_level.eventson = False
            self.slider_width.eventson = False
            self.slider_level.set_val(self.window_level)
            self.slider_width.set_val(self.window_width)
            self.slider_level.eventson = True
            self.slider_width.eventson = True

            self._update_clim()
            self._update_info()
            self.fig.canvas.draw_idle()

    def _on_key(self, event):
        # Scorciatoie da tastiera
        if event.key == "1":
            self.apply_window_preset(40, 350)
        elif event.key == "2":
            self.apply_window_preset(150, 600)
        elif event.key == "3":
            self.apply_window_preset(-600, 1500)
        elif event.key == "4":
            self.apply_window_preset(400, 1800)
        elif event.key == "0":
            self.apply_window_preset(None, None)
        elif event.key in ["m", "M"]:
            self._toggle_mask()
        elif event.key in ["up", "right"]:
            self.slider_z.set_val(min(self.shape[2] - 1, self.curr_z + 1))
        elif event.key in ["down", "left"]:
            self.slider_z.set_val(max(0, self.curr_z - 1))

    def show(self):
        plt.show()


def launch_viewer(image_path: Optional[str] = None, mask_path: Optional[str] = None):
    """
    Avvia il visualizzatore. Se image_path non è fornito, mostra una finestra di dialogo
    Tkinter per selezionare il file NIfTI (.nii, .nii.gz).
    """
    if not image_path:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        image_path = filedialog.askopenfilename(
            title="Seleziona la Scansione NIfTI (.nii, .nii.gz)",
            filetypes=[("NIfTI Image", "*.nii.gz *.nii"), ("Tutti i file", "*.*")]
        )
        root.destroy()
        if not image_path:
            print("Nessun file selezionato. Chiusura.")
            return

    viewer = NiftiViewerMPR(image_path=image_path, mask_path=mask_path)
    viewer.show()


def main():
    parser = argparse.ArgumentParser(
        description="Visualizzatore 3D Multi-Planare (MPR) per immagini NIfTI e maschere cardiache."
    )
    parser.add_argument("input", nargs="?", default=None, help="Percorso al file NIfTI (.nii, .nii.gz)")
    parser.add_argument("-m", "--mask", default=None, help="Percorso alla maschera NIfTI da sovrapporre (.nii.gz)")

    args = parser.parse_args()
    launch_viewer(image_path=args.input, mask_path=args.mask)


if __name__ == "__main__":
    main()
