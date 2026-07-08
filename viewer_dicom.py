import os
import tkinter as tk
from tkinter import filedialog, messagebox
import pydicom
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.widgets import Slider
import pyvista as pv
import vtk

# Disabilita i noiosi warning di VTK su OpenGL texture sizes
vtk.vtkObject.GlobalWarningDisplayOff()

class DicomViewerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Viewer TAC Cardiologiche")
        self.root.geometry("450x380")
        self.volume = None
        self.cartella_corrente = ""

        # --- UI SETUP ---
        tk.Label(root, text="Pannello di Controllo DICOM", font=("Arial", 16, "bold")).pack(pady=15)
        
        self.lbl_status = tk.Label(root, text="🔴 Nessun volume caricato", fg="red", font=("Arial", 12))
        self.lbl_status.pack(pady=10)
        
        self.lbl_info = tk.Label(root, text="", font=("Arial", 10), fg="gray")
        self.lbl_info.pack(pady=5)

        self.btn_load = tk.Button(root, text="📁 1. Seleziona Cartella Paziente", command=self.carica_dati, width=30, height=2)
        self.btn_load.pack(pady=5)
        
        self.btn_2d = tk.Button(root, text="🖼️ 2. Apri Slicer 2D", command=self.apri_2d, state=tk.DISABLED, width=30, height=2)
        self.btn_2d.pack(pady=5)
        
        self.btn_3d = tk.Button(root, text="🧊 3. Apri Rendering 3D", command=self.apri_3d, state=tk.DISABLED, width=30, height=2)
        self.btn_3d.pack(pady=5)

    def seleziona_serie(self, series_info):
        """Gestisce le serie multiple con una finestra di dialogo modale."""
        if len(series_info) == 1:
            return list(series_info.keys())[0]

        top = tk.Toplevel(self.root)
        top.title("Acquisizioni Multiple")
        top.geometry("450x300")
        
        tk.Label(top, text="Seleziona quale serie elaborare:", pady=10).pack()
        
        listbox = tk.Listbox(top, width=60, height=10)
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
        """Logica di estrazione e conversione DICOM."""
        cartella = filedialog.askdirectory(title="Seleziona la cartella con la TAC")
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
                                series_info[uid] = {'desc': desc, 'files': []}
                            series_info[uid]['files'].append(filepath)
                    except Exception:
                        continue

        if not series_info:
            messagebox.showwarning("Attenzione", "Nessun file DICOM con coordinate spaziali trovato.")
            self.lbl_status.config(text="🔴 Errore caricamento", fg="red")
            return

        uid_scelto = self.seleziona_serie(series_info)
        if not uid_scelto:
            self.lbl_status.config(text="🔴 Operazione annullata", fg="red")
            return

        file_selezionati = series_info[uid_scelto]['files']
        datasets = [pydicom.dcmread(f) for f in file_selezionati]
        datasets.sort(key=lambda x: float(x.ImagePositionPatient[2]))

        shapes = set(ds.pixel_array.shape for ds in datasets)
        if len(shapes) > 1:
            messagebox.showerror("Errore", f"Le immagini hanno dimensioni diverse: {shapes}")
            self.lbl_status.config(text="🔴 Errore forma dati", fg="red")
            return

        # Generazione Volume
        volume = np.stack([ds.pixel_array for ds in datasets])
        
        # Conversione in Unità Hounsfield
        for i, ds in enumerate(datasets):
            if 'RescaleSlope' in ds and 'RescaleIntercept' in ds:
                slope = ds.RescaleSlope
                intercept = ds.RescaleIntercept
                volume[i] = volume[i] * slope + intercept

        # Aggiornamento dello stato dell'app
        self.volume = volume
        self.cartella_corrente = cartella
        
        self.lbl_status.config(text="🟢 Volume Pronto", fg="green")
        self.lbl_info.config(text=f"Serie: {series_info[uid_scelto]['desc']}\nDimensioni: {self.volume.shape}")
        
        # Sblocca i pulsanti per le visualizzazioni
        self.btn_2d.config(state=tk.NORMAL)
        self.btn_3d.config(state=tk.NORMAL)

    def apri_2d(self):
        """Avvia Matplotlib. Mette in pausa l'app principale finché non viene chiuso."""
        if self.volume is None:
            return

        fig, ax = plt.subplots(figsize=(8, 8))
        fig.canvas.manager.set_window_title("Slicer Assiale 2D")
        plt.subplots_adjust(bottom=0.15)

        vmin, vmax = -160, 240 # Preset Cuore/Tessuti Molli
        
        idx_iniziale = self.volume.shape[0] // 2
        im = ax.imshow(self.volume[idx_iniziale], cmap='gray', vmin=vmin, vmax=vmax)
        ax.set_title(f"Fetta {idx_iniziale}/{self.volume.shape[0]-1}\nTrascina il mouse sull'immagine per regolare Luminosità/Contrasto")
        ax.axis('off')

        ax_slider = plt.axes([0.15, 0.05, 0.7, 0.03])
        slider = Slider(ax_slider, 'Fetta', 0, self.volume.shape[0] - 1, valinit=idx_iniziale, valfmt='%0.0f')

        def update(val):
            idx = int(slider.val)
            im.set_data(self.volume[idx])
            ax.set_title(f"Fetta {idx}/{self.volume.shape[0]-1}\nTrascina il mouse sull'immagine per regolare Luminosità/Contrasto")
            fig.canvas.draw_idle()

        slider.on_changed(update)

        # --- LOGICA DRAG MOUSE PER WINDOW/LEVEL ---
        state = {'dragging': False, 'x0': 0, 'y0': 0, 'wl': (vmin+vmax)/2, 'ww': vmax-vmin}
        
        def on_press(event):
            # Se il clic è dentro l'asse dell'immagine (non sullo slider)
            if event.inaxes == ax:
                state['dragging'] = True
                state['x0'] = event.x
                state['y0'] = event.y
                c_vmin, c_vmax = im.get_clim()
                state['wl'] = (c_vmax + c_vmin) / 2
                state['ww'] = c_vmax - c_vmin

        def on_motion(event):
            if state['dragging'] and event.x is not None and event.y is not None:
                dx = event.x - state['x0']
                dy = event.y - state['y0']
                
                # Sensibilità: 3 Unità Hounsfield per pixel di trascinamento
                new_ww = max(1, state['ww'] + dx * 3)
                new_wl = state['wl'] - dy * 3
                
                im.set_clim(vmin=new_wl - new_ww / 2, vmax=new_wl + new_ww / 2)
                fig.canvas.draw_idle()

        def on_release(event):
            state['dragging'] = False

        fig.canvas.mpl_connect('button_press_event', on_press)
        fig.canvas.mpl_connect('motion_notify_event', on_motion)
        fig.canvas.mpl_connect('button_release_event', on_release)
        # ------------------------------------------

        plt.show() # Blocca finché la finestra non viene chiusa dall'utente

    def apri_3d(self):
        """Avvia PyVista permettendo di modificare i parametri in tempo reale."""
        if self.volume is None:
            return
            
        # Se la finestra delle impostazioni esiste già, portala in primo piano
        if hasattr(self, 'top_3d') and self.top_3d.winfo_exists():
            self.top_3d.lift()
            return

        print("Preparazione modello 3D...")
        vol_render = self.volume.copy()
        
        MAX_DIM = 2000
        z_dim, y_dim, x_dim = vol_render.shape
        step_z, step_xy = 1, 1
        
        # Protezione Hardware
        if z_dim > MAX_DIM:
            step_z = int(np.ceil(z_dim / MAX_DIM))
            vol_render = vol_render[::step_z, :, :]
            
        if x_dim > MAX_DIM or y_dim > MAX_DIM:
            step_xy = 2
            vol_render = vol_render[:, ::step_xy, ::step_xy]

        grid = pv.ImageData()
        grid.dimensions = np.array(vol_render.shape)[::-1] 
        grid.spacing = (1.0 * step_xy, 1.0 * step_xy, 1.0 * step_z)
        grid.point_data["Density"] = vol_render.flatten()

        # Finestra di dialogo per inserire Min, Max e scegliere i Preset
        self.top_3d = tk.Toplevel(self.root)
        self.top_3d.title("Impostazioni 3D")
        self.top_3d.geometry("350x250")
        
        tk.Label(self.top_3d, text="Imposta i parametri di visualizzazione:", font=("Arial", 12, "bold")).pack(pady=10)
        
        # Frame per i preset
        frame_preset = tk.Frame(self.top_3d)
        frame_preset.pack(pady=5)
        tk.Label(frame_preset, text="Preset:").pack(side=tk.LEFT)
        
        vol_min = int(self.volume.min())
        vol_max = int(self.volume.max())
        
        presets = {
            "Ossa (Bone)": {"clim": [200, 1000], "cmap": "bone", "opacity": "linear"},
            "Polmoni (Lung)": {"clim": [-1000, 0], "cmap": "bone", "opacity": [0.0, 0.0, 0.3, 0.0, 0.0]},
            "Tessuti Molli (Soft Tissue)": {"clim": [-50, 250], "cmap": "bone", "opacity": "linear"},
            "Vasi / Angio": {"clim": [100, 400], "cmap": "jet", "opacity": "linear"},
            "Cervello (Brain)": {"clim": [20, 100], "cmap": "bone", "opacity": "linear"},
            "Tutto il volume": {"clim": [vol_min, vol_max], "cmap": "bone", "opacity": "linear"}
        }
        
        preset_var = tk.StringVar(value="Ossa (Bone)")
        
        # Frame per Min e Max manuali
        frame_val = tk.Frame(self.top_3d)
        frame_val.pack(pady=15)
        
        tk.Label(frame_val, text="Min:").grid(row=0, column=0, padx=5)
        entry_min = tk.Entry(frame_val, width=10)
        entry_min.grid(row=0, column=1, padx=5)
        
        tk.Label(frame_val, text="Max:").grid(row=0, column=2, padx=5)
        entry_max = tk.Entry(frame_val, width=10)
        entry_max.grid(row=0, column=3, padx=5)
        
        def on_preset_change(*args):
            p = presets.get(preset_var.get())
            if p:
                entry_min.delete(0, tk.END)
                entry_min.insert(0, str(p["clim"][0]))
                entry_max.delete(0, tk.END)
                entry_max.insert(0, str(p["clim"][1]))
                
        preset_var.trace_add("write", on_preset_change)
        
        preset_menu = tk.OptionMenu(frame_preset, preset_var, *presets.keys())
        preset_menu.pack(side=tk.LEFT, padx=5)
        
        # Inizializza con i valori del preset di default
        on_preset_change()

        def applica_e_mostra():
            try:
                vmin = float(entry_min.get())
                vmax = float(entry_max.get())
            except ValueError:
                messagebox.showerror("Errore", "I valori Min e Max devono essere numerici.")
                return
                
            p = presets.get(preset_var.get(), presets["Ossa (Bone)"])
            cmap = p["cmap"]
            opacity = p["opacity"]
            
            if not hasattr(self, 'plotter_3d') or self.plotter_3d is None:
                self.plotter_3d = pv.Plotter(title="Rendering Volumetrico 3D")
                self.plotter_3d.add_volume(grid, cmap=cmap, clim=[vmin, vmax], opacity=opacity, name="medical_vol")
                self.plotter_3d.show(interactive_update=True)
                
                def update_vtk():
                    if hasattr(self, 'plotter_3d') and self.plotter_3d is not None:
                        try:
                            self.plotter_3d.update()
                            self.root.after(50, update_vtk)
                        except Exception:
                            self.plotter_3d = None
                            
                self.root.after(50, update_vtk)
            else:
                try:
                    self.plotter_3d.clear()
                    self.plotter_3d.add_volume(grid, cmap=cmap, clim=[vmin, vmax], opacity=opacity, name="medical_vol")
                except Exception:
                    # Se era stato chiuso dal tasto X, lo ricreiamo
                    self.plotter_3d = None
                    applica_e_mostra()

        tk.Button(self.top_3d, text="✅ Applica / Aggiorna", command=applica_e_mostra, width=20, height=2).pack(pady=10)
        
        # All'apertura, mostra subito il 3D con i valori preimpostati (Ossa)
        applica_e_mostra()

if __name__ == "__main__":
    # Inizializza l'interfaccia principale di Tkinter
    root = tk.Tk()
    app = DicomViewerApp(root)
    # Avvia il loop dell'applicazione (rimane in ascolto degli eventi)
    root.mainloop()