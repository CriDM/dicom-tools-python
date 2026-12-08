import os
import tkinter as tk
from tkinter import filedialog, messagebox
import pydicom
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.widgets import RectangleSelector, Slider, RangeSlider, Button
# import pyvista as pv
# import vtk

try:
    # pyrefly: ignore [missing-import]
    import nibabel as nib
    HAS_NIBABEL = True
except ImportError:
    HAS_NIBABEL = False

# Disabilita i noiosi warning di VTK su OpenGL texture sizes
# vtk.vtkObject.GlobalWarningDisplayOff()

class DicomCropperApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Cropper TAC (Selezione Regione)")
        self.root.geometry("500x550")
        
        self.volume = None
        self.datasets = []
        self.cartella_corrente = ""
        
        # Variabili di selezione (parallelepipedo)
        self.z_min = 0
        self.z_max = 0
        self.y_min = 0
        self.y_max = 0
        self.x_min = 0
        self.x_max = 0
        
        self.setup_ui()

    def setup_ui(self):
        tk.Label(self.root, text="Ritaglia Volume DICOM", font=("Arial", 16, "bold")).pack(pady=10)
        
        self.lbl_status = tk.Label(self.root, text="🔴 Nessun volume caricato", fg="red", font=("Arial", 12))
        self.lbl_status.pack(pady=5)
        
        self.lbl_info = tk.Label(self.root, text="", font=("Arial", 10), fg="gray")
        self.lbl_info.pack(pady=5)
        
        self.btn_load = tk.Button(self.root, text="📁 1. Carica Cartella TAC", command=self.carica_dati, width=30, height=2)
        self.btn_load.pack(pady=5)

        self.root.geometry("520x680")
        
        # Preset Anatomici
        frame_anat = tk.LabelFrame(self.root, text="Preset ROI Anatomici (Stima Posizione/Dimensioni)")
        frame_anat.pack(pady=5, fill="x", padx=20)
        
        tk.Label(frame_anat, text="Preset Anatomia:").grid(row=0, column=0, padx=5, pady=5)
        self.roi_preset_var = tk.StringVar(value="Manuale")
        presets_roi = ["Manuale", "Cuore (~15x15x15 cm)", "Polmoni (~30x25x30 cm)", "Aorta Thoracic (~10x10x20 cm)"]
        self.menu_roi = tk.OptionMenu(frame_anat, self.roi_preset_var, *presets_roi, command=self.applica_preset_anatomico)
        self.menu_roi.grid(row=0, column=1, padx=5, pady=5)

        # Selezione
        frame_sel = tk.LabelFrame(self.root, text="Selezione Regione (ROI)")
        frame_sel.pack(pady=5, fill="x", padx=20)
        
        self.btn_2d = tk.Button(frame_sel, text="🖼️ 2. Seleziona ROI (Assiale + Coronale)", command=self.apri_2d, state=tk.DISABLED, width=30)
        self.btn_2d.pack(pady=5)

        self.lbl_roi = tk.Label(frame_sel, text="ROI: Non definita", fg="blue")
        self.lbl_roi.pack(pady=5)



        # Export
        frame_exp = tk.LabelFrame(self.root, text="Esportazione")
        frame_exp.pack(pady=5, fill="x", padx=20)
        
        tk.Label(frame_exp, text="Formato:").grid(row=0, column=0, padx=5, pady=5)
        self.format_var = tk.StringVar(value="DICOM")
        formati = ["DICOM", "Numpy (.npy)", "NIfTI (.nii)"]
        self.format_menu = tk.OptionMenu(frame_exp, self.format_var, *formati)
        self.format_menu.grid(row=0, column=1, padx=5, pady=5)
        
        self.btn_export = tk.Button(frame_exp, text="💾 4. Esporta Ritaglio", command=self.esporta, state=tk.DISABLED, width=20, bg="lightgreen")
        self.btn_export.grid(row=0, column=2, padx=5, pady=5)

    def seleziona_serie(self, series_info):
        """Gestisce le serie con una finestra di dialogo modale."""
        top = tk.Toplevel(self.root)
        top.title("Acquisizioni Multiple")
        top.geometry("450x300")
        tk.Label(top, text="Seleziona quale serie ritagliare:", pady=10).pack()
        listbox = tk.Listbox(top, width=90, height=12)
        listbox.pack(padx=10, pady=10)
        uids = list(series_info.keys())
        for uid in uids:
            info = series_info[uid]
            desc = info.get('desc', 'Sconosciuta')
            listbox.insert(tk.END, f"{desc} ({len(info['files'])} fette)")
        listbox.selection_set(0)

        risultato = [None]
        def conferma():
            selezione = listbox.curselection()
            if selezione:
                risultato[0] = uids[selezione[0]]
            top.destroy()
            
        tk.Button(top, text="Carica Selezionata", command=conferma).pack(pady=10)
        top.grab_set()
        self.root.wait_window(top)
        return risultato[0]

    def carica_dati(self):
        # Imposta la cartella di default su Desktop/tesi
        base_dir = os.path.expanduser("~/Desktop/tesi")
        if not os.path.exists(base_dir):
            base_dir = os.path.expanduser("~/Desktop")
            
        cartella = filedialog.askdirectory(title="Seleziona la cartella con la TAC", initialdir=base_dir)
        if not cartella:
            return

        self.lbl_status.config(text="⏳ Lettura file in corso...", fg="orange")
        self.root.update()

        series_info = {}
        for root_dir, _, files in os.walk(cartella):
            for f in files:
                if f.lower().endswith('.dcm') or f.lower().startswith('im'):
                    filepath = os.path.join(root_dir, f)
                    try:
                        ds = pydicom.dcmread(filepath, stop_before_pixels=True)
                        if 'ImagePositionPatient' in ds and 'SeriesInstanceUID' in ds:
                            uid = ds.SeriesInstanceUID
                            if uid not in series_info:
                                desc = ds.SeriesDescription if 'SeriesDescription' in ds else "Serie Sconosciuta"
                                patient = str(ds.PatientName) if 'PatientName' in ds else "Sconosciuto"
                                study = ds.StudyDescription if 'StudyDescription' in ds else "Senza Studio"
                                series_info[uid] = {'desc': f"{patient} | {study} | {desc}", 'files': []}
                            series_info[uid]['files'].append(filepath)
                    except Exception:
                        continue

        if not series_info:
            messagebox.showwarning("Attenzione", "Nessun file DICOM con coordinate spaziali trovato.")
            self.lbl_status.config(text="🔴 Errore caricamento", fg="red")
            return

        self.last_series_info = series_info
        self.cartella_corrente = cartella
        self._seleziona_e_carica_serie()

    def _seleziona_e_carica_serie(self):
        if not hasattr(self, 'last_series_info'): return
        
        uid_scelto = self.seleziona_serie(self.last_series_info)
        if not uid_scelto:
            self.lbl_status.config(text="🔴 Operazione annullata", fg="red")
            return

        file_selezionati = self.last_series_info[uid_scelto]['files']
        self.datasets = [pydicom.dcmread(f) for f in file_selezionati]
        self.datasets.sort(key=lambda x: float(x.ImagePositionPatient[2]))

        # Check shapes
        shapes = set(ds.pixel_array.shape for ds in self.datasets)
        if len(shapes) > 1:
            messagebox.showerror("Errore", f"Le immagini hanno dimensioni diverse: {shapes}")
            self.lbl_status.config(text="🔴 Errore forma dati", fg="red")
            return

        # Generazione Volume grezzo
        self.volume = np.stack([ds.pixel_array for ds in self.datasets])
        
        # Inizializza bounds
        self.z_max, self.y_max, self.x_max = self.volume.shape
        self.z_min, self.y_min, self.x_min = 0, 0, 0
        
        # Applica eventuale preset selezionato
        if hasattr(self, 'roi_preset_var') and self.roi_preset_var.get() != "Manuale":
            self.applica_preset_anatomico()
        else:
            self.aggiorna_label_roi()

        self.lbl_status.config(text="🟢 Volume Pronto", fg="green")
        self.lbl_info.config(text=f"Serie: {self.last_series_info[uid_scelto]['desc']}\nDimensioni: {self.volume.shape}")
        
        self.btn_2d.config(state=tk.NORMAL)
        self.btn_export.config(state=tk.NORMAL)

    def aggiorna_label_roi(self):
        txt = f"ROI: X[{self.x_min}:{self.x_max}], Y[{self.y_min}:{self.y_max}], Z[{self.z_min}:{self.z_max}]"
        self.lbl_roi.config(text=txt)

    def apri_2d(self):
        if self.volume is None: return

        # Prepariamo un volume in HU solo per visualizzarlo correttamente
        vol_hu = self.volume.astype(np.float32).copy()
        for i, ds in enumerate(self.datasets):
            if 'RescaleSlope' in ds and 'RescaleIntercept' in ds:
                vol_hu[i] = vol_hu[i] * ds.RescaleSlope + ds.RescaleIntercept

        spacing_x, spacing_y = 1.0, 1.0
        spacing_z = 1.0
        if 'PixelSpacing' in self.datasets[0]:
            spacing_y, spacing_x = [float(v) for v in self.datasets[0].PixelSpacing]
        if 'SliceThickness' in self.datasets[0]:
            spacing_z = float(self.datasets[0].SliceThickness)
        aspect_coronale = spacing_z / spacing_x

        fig, (ax_ass, ax_cor) = plt.subplots(1, 2, figsize=(14, 7))
        fig.canvas.manager.set_window_title("Seleziona ROI (Assiale e Coronale)")
        
        # Massimizza la finestra senza nascondere la barra di sistema del Mac
        try:
            # Per backend TkAgg
            fig.canvas.manager.window.state('zoomed')
        except Exception:
            try:
                # Per backend Qt
                fig.canvas.manager.window.showMaximized()
            except Exception:
                pass
                
        plt.subplots_adjust(bottom=0.3) # Più spazio per gli slider sotto

        vmin, vmax = -160, 240
        z_cur = self.volume.shape[0] // 2
        y_cur = self.volume.shape[1] // 2
        
        im_ass = ax_ass.imshow(vol_hu[z_cur, :, :], cmap='gray', vmin=vmin, vmax=vmax)
        ax_ass.set_title("VISTA ASSIALE\nDisegna per limitare X e Y")
        
        im_cor = ax_cor.imshow(vol_hu[:, y_cur, :], cmap='gray', vmin=vmin, vmax=vmax, aspect=aspect_coronale)
        ax_cor.set_title("VISTA CORONALE\nDisegna o usa gli slider per limitare Z")
        
        # Rettangoli iniziali
        rect_ass = plt.Rectangle((self.x_min, self.y_min), self.x_max - self.x_min, self.y_max - self.y_min, 
                                 fill=False, edgecolor='red', linewidth=2)
        ax_ass.add_patch(rect_ass)
        
        rect_cor = plt.Rectangle((self.x_min, self.z_min), self.x_max - self.x_min, self.z_max - self.z_min, 
                                 fill=False, edgecolor='red', linewidth=2)
        ax_cor.add_patch(rect_cor)

        # SLIDER SCORRIMENTO FETTE
        ax_zcur = plt.axes([0.15, 0.2, 0.3, 0.03])
        slider_zcur = Slider(ax_zcur, 'Fetta Assiale', 0, self.volume.shape[0] - 1, valinit=z_cur, valfmt='%0.0f')

        ax_ycur = plt.axes([0.65, 0.2, 0.3, 0.03])
        slider_ycur = Slider(ax_ycur, 'Fetta Coronale', 0, self.volume.shape[1] - 1, valinit=y_cur, valfmt='%0.0f')

        # RANGE SLIDER PER Z LIMITS
        ax_z_range = plt.axes([0.2, 0.1, 0.6, 0.03])
        slider_z_range = RangeSlider(ax_z_range, 'Range Z (Inizio-Fine)', 0, self.volume.shape[0] - 1, valinit=(self.z_min, self.z_max), valfmt='%0.0f')

        # PULSANTI AZIONE (Cambia Serie, Annulla, Salva)
        ax_btn_cambia = plt.axes([0.15, 0.02, 0.2, 0.05])
        btn_cambia = Button(ax_btn_cambia, 'Cambia Serie TAC', color='lightblue', hovercolor='skyblue')

        ax_btn_annulla = plt.axes([0.4, 0.02, 0.2, 0.05])
        btn_annulla = Button(ax_btn_annulla, 'Annulla', color='lightcoral', hovercolor='salmon')

        ax_btn_salva = plt.axes([0.65, 0.02, 0.2, 0.05])
        btn_salva = Button(ax_btn_salva, 'Applica ed Esporta', color='lightgreen', hovercolor='palegreen')

        updating_sliders = [False]

        def update_z_limits(val):
            if updating_sliders[0]: return
            self.z_min = int(val[0])
            self.z_max = int(val[1])
            sync_rects()
            
        slider_z_range.on_changed(update_z_limits)
        
        def on_cambia(event):
            plt.close(fig)
            self.root.after(100, self._riapri_con_nuova_serie)

        def on_annulla(event):
            plt.close(fig)

        def on_salva(event):
            plt.close(fig)
            self.esporta()
            
        btn_cambia.on_clicked(on_cambia)
        btn_annulla.on_clicked(on_annulla)
        btn_salva.on_clicked(on_salva)

        def update_zcur(val):
            im_ass.set_data(vol_hu[int(slider_zcur.val), :, :])
            fig.canvas.draw_idle()
            
        def update_ycur(val):
            im_cor.set_data(vol_hu[:, int(slider_ycur.val), :])
            fig.canvas.draw_idle()
            
        slider_zcur.on_changed(update_zcur)
        slider_ycur.on_changed(update_ycur)

        def on_scroll(event):
            step = 1
            if event.inaxes == ax_ass:
                if event.button == 'up':
                    slider_zcur.set_val(min(slider_zcur.val + step, slider_zcur.valmax))
                elif event.button == 'down':
                    slider_zcur.set_val(max(slider_zcur.val - step, slider_zcur.valmin))
            elif event.inaxes == ax_cor:
                if event.button == 'up':
                    slider_ycur.set_val(min(slider_ycur.val + step, slider_ycur.valmax))
                elif event.button == 'down':
                    slider_ycur.set_val(max(slider_ycur.val - step, slider_ycur.valmin))

        fig.canvas.mpl_connect('scroll_event', on_scroll)

        def sync_rects():
            rect_ass.set_bounds(self.x_min, self.y_min, self.x_max - self.x_min, self.y_max - self.y_min)
            rect_cor.set_bounds(self.x_min, self.z_min, self.x_max - self.x_min, self.z_max - self.z_min)
            try:
                self.rs_ass.extents = (self.x_min, self.x_max, self.y_min, self.y_max)
                self.rs_cor.extents = (self.x_min, self.x_max, self.z_min, self.z_max)
            except Exception:
                pass
            fig.canvas.draw_idle()

        def onselect_ass(eclick, erelease):
            x1, x2, y1, y2 = self.rs_ass.extents
            self.x_min, self.x_max = int(max(0, x1)), int(min(self.volume.shape[2], x2))
            self.y_min, self.y_max = int(max(0, y1)), int(min(self.volume.shape[1], y2))
            sync_rects()

        def onselect_cor(eclick, erelease):
            x1, x2, z1, z2 = self.rs_cor.extents
            self.x_min, self.x_max = int(max(0, x1)), int(min(self.volume.shape[2], x2))
            self.z_min, self.z_max = int(max(0, z1)), int(min(self.volume.shape[0], z2))
            sync_rects()
            
            # Aggiorna gli slider senza loop
            updating_sliders[0] = True
            slider_z_range.set_val((self.z_min, self.z_max))
            updating_sliders[0] = False

        rs_kwargs = dict(useblit=True, button=[1], minspanx=5, minspany=5, spancoords='pixels', interactive=True)
        try:
            self.rs_ass = RectangleSelector(ax_ass, onselect_ass, drag_from_anywhere=True, **rs_kwargs)
            self.rs_cor = RectangleSelector(ax_cor, onselect_cor, drag_from_anywhere=True, **rs_kwargs)
        except TypeError:
            self.rs_ass = RectangleSelector(ax_ass, onselect_ass, **rs_kwargs)
            self.rs_cor = RectangleSelector(ax_cor, onselect_cor, **rs_kwargs)
            
        sync_rects()

        def on_close(event):
            if self.z_max <= self.z_min: self.z_max = self.z_min + 1
            if self.y_max <= self.y_min: self.y_max = self.y_min + 1
            if self.x_max <= self.x_min: self.x_max = self.x_min + 1
            self.aggiorna_label_roi()

        fig.canvas.mpl_connect('close_event', on_close)
        plt.show()

    def _riapri_con_nuova_serie(self):
        self._seleziona_e_carica_serie()
        if self.volume is not None:
            self.apri_2d()

    def applica_preset_anatomico(self, choice=None):
        if self.volume is None: return
        
        preset = self.roi_preset_var.get()
        if preset == "Manuale": return

        nz, ny, nx = self.volume.shape
        ds_ref = self.datasets[0]
        
        spacing_x, spacing_y = 1.0, 1.0
        spacing_z = 1.0
        if 'PixelSpacing' in ds_ref:
            spacing_x, spacing_y = [float(v) for v in ds_ref.PixelSpacing]
        if 'SliceThickness' in ds_ref:
            spacing_z = float(ds_ref.SliceThickness)

        # Centri predefiniti
        cx, cy, cz = nx // 2, ny // 2, nz // 2

        if "Cuore" in preset:
            # Cuore ~ 150mm x 150mm x 150mm (spostato più in alto rispetto al centro dell'addome)
            dx = int(150 / spacing_x)
            dy = int(150 / spacing_y)
            dz = int(150 / spacing_z)
            cz_heart = int(nz * 0.35) # Spostato verso la parte alta (torace)
            self.x_min = max(0, cx - int(dx * 0.4))
            self.x_max = min(nx, cx + int(dx * 0.6))
            self.y_min = max(0, cy - int(dy * 0.6))
            self.y_max = min(ny, cy + int(dy * 0.4))
            self.z_min = max(0, cz_heart - dz // 2)
            self.z_max = min(nz, cz_heart + dz // 2)

        elif "Polmoni" in preset:
            # Polmoni ~ 300mm x 250mm x 300mm
            dx = int(300 / spacing_x)
            dy = int(250 / spacing_y)
            dz = int(300 / spacing_z)
            self.x_min = max(0, cx - dx // 2)
            self.x_max = min(nx, cx + dx // 2)
            self.y_min = max(0, cy - dy // 2)
            self.y_max = min(ny, cy + dy // 2)
            self.z_min = max(0, cz - dz // 2)
            self.z_max = min(nz, cz + dz // 2)

        elif "Aorta" in preset:
            # Aorta Thoracic ~ 100mm x 100mm x 200mm
            dx = int(100 / spacing_x)
            dy = int(100 / spacing_y)
            dz = int(200 / spacing_z)
            self.x_min = max(0, cx - dx // 2)
            self.x_max = min(nx, cx + dx // 2)
            self.y_min = max(0, cy - dy // 2)
            self.y_max = min(ny, cy + dy // 2)
            self.z_min = max(0, cz - dz // 2)
            self.z_max = min(nz, cz + dz // 2)

        self.aggiorna_label_roi()



    def esporta(self):
        if self.volume is None: return
        if self.x_min >= self.x_max or self.y_min >= self.y_max or self.z_min >= self.z_max:
            messagebox.showerror("Errore", "La ROI non è valida. Controlla le dimensioni.")
            return

        formato = self.format_var.get()
        cartella_out = filedialog.askdirectory(title="Seleziona cartella di destinazione per l'export")
        if not cartella_out: return

        # 1. Estrarre il sub-volume grezzo
        sub_volume = self.volume[self.z_min:self.z_max, self.y_min:self.y_max, self.x_min:self.x_max]
        subset_ds = self.datasets[self.z_min:self.z_max]


        if formato == "DICOM":
            messagebox.showwarning("Avviso Esportazione DICOM", "Attenzione: L'esportazione di un ritaglio in DICOM modificherà i metadati spaziali e di immagine (Rows, Columns, ImagePositionPatient). I file generati sono perfetti per la ricerca e l'analisi locale, ma potrebbero non essere validati se inviati nuovamente a PACS clinici severi.")
            self._esporta_dicom(sub_volume, cartella_out)
        
        elif formato == "Numpy (.npy)":
            vol_hu = self._converti_in_hu(sub_volume, subset_ds)
            out_path = os.path.join(cartella_out, "crop.npy")
            np.save(out_path, vol_hu)
            messagebox.showinfo("Successo", f"Esportato in Numpy: {out_path}")
            
        elif formato == "NIfTI (.nii)":
            if not HAS_NIBABEL:
                messagebox.showerror("Errore", "La libreria 'nibabel' non è installata.\nEsegui: pip install nibabel")
                return
            vol_hu = self._converti_in_hu(sub_volume, subset_ds)
            vol_nii = np.transpose(vol_hu, (2, 1, 0))
            
            spacing_x, spacing_y = 1.0, 1.0
            spacing_z = 1.0
            ds_ref = self.datasets[self.z_min]
            if 'PixelSpacing' in ds_ref:
                spacing_x, spacing_y = ds_ref.PixelSpacing
            if 'SliceThickness' in ds_ref:
                spacing_z = ds_ref.SliceThickness
                
            affine = np.diag([spacing_x, spacing_y, spacing_z, 1.0])
            nifti_img = nib.Nifti1Image(vol_nii, affine)
            out_path = os.path.join(cartella_out, "crop.nii.gz")
            nib.save(nifti_img, out_path)
            messagebox.showinfo("Successo", f"Esportato in NIfTI: {out_path}")

    def _converti_in_hu(self, raw_volume, datasets_subset):
        vol_hu = raw_volume.astype(np.float32).copy()
        for i, ds in enumerate(datasets_subset):
            if 'RescaleSlope' in ds and 'RescaleIntercept' in ds:
                vol_hu[i] = vol_hu[i] * ds.RescaleSlope + ds.RescaleIntercept
        return vol_hu

    def _esporta_dicom(self, sub_volume, out_dir):
        import pydicom.uid
        subset_ds = self.datasets[self.z_min:self.z_max]
        export_folder = os.path.join(out_dir, "DICOM_Cropped")
        os.makedirs(export_folder, exist_ok=True)
        
        for i, ds in enumerate(subset_ds):
            new_ds = ds.copy()
            
            # Forza l'array in un blocco di memoria contiguo per non sballare l'ordine dei pixel
            slice_data = np.ascontiguousarray(sub_volume[i])
            
            # Necessario assicurare che slice_data sia del tipo corretto
            new_ds.PixelData = slice_data.tobytes()
            new_ds.Rows, new_ds.Columns = slice_data.shape
            
            # Fondamentale: Aggiorna il Transfer Syntax a "Grezzo, non compresso" (Explicit VR Little Endian)
            # Altrimenti i viewer impazziscono se l'originale era compresso (es. JPEG)
            new_ds.file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
            new_ds.is_little_endian = True
            new_ds.is_implicit_VR = False
            
            # Ricalcolo rigoroso della posizione spaziale (ImagePositionPatient)
            if 'ImagePositionPatient' in new_ds and 'PixelSpacing' in new_ds:
                orig_pos = np.array(new_ds.ImagePositionPatient, dtype=float)
                
                # DICOM PixelSpacing è (Row Spacing, Column Spacing) = (Spaziatura_Y, Spaziatura_X)
                spacing_y, spacing_x = [float(sp) for sp in new_ds.PixelSpacing]
                
                # Prendi i coseni direzionali (ImageOrientationPatient)
                if 'ImageOrientationPatient' in new_ds:
                    iop = np.array(new_ds.ImageOrientationPatient, dtype=float)
                    row_dir = iop[0:3]
                    col_dir = iop[3:6]
                else:
                    row_dir = np.array([1.0, 0.0, 0.0])
                    col_dir = np.array([0.0, 1.0, 0.0])
                
                # self.x_min è la colonna (x), self.y_min è la riga (y)
                new_pos = orig_pos + self.x_min * spacing_x * row_dir + self.y_min * spacing_y * col_dir
                new_ds.ImagePositionPatient = [round(v, 5) for v in new_pos]
                
            out_path = os.path.join(export_folder, f"IM_{i:04d}.dcm")
            new_ds.save_as(out_path)
            
        messagebox.showinfo("Successo", f"Esportato in DICOM: {export_folder}\n{len(subset_ds)} file creati.")

if __name__ == "__main__":
    root = tk.Tk()
    app = DicomCropperApp(root)
    root.mainloop()
