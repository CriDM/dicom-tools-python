import os
import json
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

# pyrefly: ignore [missing-import]
import pydicom

def _safe_str(val):
    """Pulisce le stringhe DICOM dai caret ^ e spazi vuoti"""
    if val is None: return ""
    return str(val).replace('^', ' ').strip()

def estrai_metadati_per_json(percorso_dicom):
    """Legge l'header del DICOM e restituisce la struttura JSON (info_studio)."""
    ds = pydicom.dcmread(percorso_dicom, stop_before_pixels=True, force=True)
    
    dati = {
        "info_studio": {
            "paziente": {
                "nome": _safe_str(getattr(ds, "PatientName", "")),
                "id": _safe_str(getattr(ds, "PatientID", "")),
                "data_nascita": _safe_str(getattr(ds, "PatientBirthDate", "")),
                "sesso": _safe_str(getattr(ds, "PatientSex", ""))
            },
            "studio": {
                "uid": _safe_str(getattr(ds, "StudyInstanceUID", "")),
                "id": _safe_str(getattr(ds, "StudyID", "")),
                "data": _safe_str(getattr(ds, "StudyDate", "")),
                "ora": _safe_str(getattr(ds, "StudyTime", "")),
                "descrizione": _safe_str(getattr(ds, "StudyDescription", "")),
                "modalita": _safe_str(getattr(ds, "Modality", ""))
            },
            "scanner": {
                "produttore": _safe_str(getattr(ds, "Manufacturer", "")),
                "modello": _safe_str(getattr(ds, "ManufacturerModelName", "")),
                "istituzione": _safe_str(getattr(ds, "InstitutionName", "")),
                "medico": _safe_str(getattr(ds, "ReferringPhysicianName", ""))
            },
            "acquisizione": {
                "data_esecuzione": _safe_str(getattr(ds, "AcquisitionDate", "")),
                "ora_esecuzione": _safe_str(getattr(ds, "AcquisitionTime", "")),
                "data_creazione_cd": _safe_str(getattr(ds, "InstanceCreationDate", ""))
            }
        }
    }
    
    acq = dati["info_studio"]["acquisizione"]
    if hasattr(ds, "SliceThickness"): acq["spessore_fetta_mm"] = _safe_str(ds.SliceThickness)
    if hasattr(ds, "KVP"): acq["kv"] = _safe_str(ds.KVP)
    if hasattr(ds, "Exposure"): acq["mas"] = _safe_str(ds.Exposure)
    if hasattr(ds, "ReconstructionDiameter"): acq["fov_mm"] = _safe_str(ds.ReconstructionDiameter)
    
    if hasattr(ds, "Rows") and hasattr(ds, "Columns"):
        acq["dimensione_matrice"] = f"{ds.Rows}x{ds.Columns}"
        
    if hasattr(ds, "PixelSpacing"):
        try: acq["pixel_spacing_mm"] = f"{float(ds.PixelSpacing[0]):.3f} x {float(ds.PixelSpacing[1]):.3f}"
        except: pass
        
    return dati

def cerca_primo_dicom(cartella):
    """Cerca il primo file DICOM in una cartella o nelle sue sottocartelle."""
    for root, _, files in os.walk(cartella):
        for f in files:
            if f.lower().endswith(".dcm"):
                return Path(root) / f
    return None

class AppGeneratoreJSONMassivo(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Generatore info_tac.json Massivo")
        self.geometry("600x380")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._cartella_input = tk.StringVar()

        self._build_ui()

    def _build_ui(self):
        BG = "#1e1e2e"
        FG = "#cdd6f4"
        ACC = "#f9e2af"
        BTN_BG = "#313244"

        tk.Label(self, text="📄 Crea info_tac.json Massivo", font=("Arial", 16, "bold"), bg=BG, fg=ACC).pack(pady=15)

        frame_in = tk.LabelFrame(self, text=" Cartella Radice Pazienti ", bg=BG, fg=FG, padx=10, pady=10)
        frame_in.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_in, textvariable=self._cartella_input, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_in, text="Sfoglia", bg=ACC, fg="#1e1e2e", command=self._scegli_input).grid(row=0, column=1)

        self.text_log = tk.Text(self, height=6, width=65, bg=BTN_BG, fg="#a6e3a1", font=("Courier", 9))
        self.text_log.pack(padx=20, pady=10)

        self.progress = ttk.Progressbar(self, length=560, mode="determinate")
        self.progress.pack(padx=20, pady=5)

        self.btn_avvia = tk.Button(self, text="⚙️ Avvia Generazione Massiva", font=("Arial", 12, "bold"), bg="#a6e3a1", fg="#1e1e2e", command=self._avvia_processo)
        self.btn_avvia.pack(pady=10)

    def _scegli_input(self):
        d = filedialog.askdirectory(title="Seleziona la cartella radice")
        if d: self._cartella_input.set(d)

    def _log(self, messaggio):
        self.text_log.insert(tk.END, messaggio + "\n")
        self.text_log.see(tk.END)

    def _avvia_processo(self):
        cartella = self._cartella_input.get().strip()

        if not os.path.isdir(cartella):
            messagebox.showwarning("Attenzione", "Seleziona una cartella valida.")
            return

        self.btn_avvia.config(state=tk.DISABLED)
        self.text_log.delete(1.0, tk.END)
        self.progress["value"] = 0

        threading.Thread(target=self._esegui_batch, args=(cartella,), daemon=True).start()

    def _esegui_batch(self, radice_input):
        radice = Path(radice_input)
        sottocartelle = [d for d in radice.iterdir() if d.is_dir()]
        totale = len(sottocartelle)
        
        if totale == 0:
            self.after(0, lambda: self._log("❌ Nessuna cartella trovata."))
            self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))
            return

        self.after(0, lambda: self._log(f"🔍 Trovate {totale} cartelle da elaborare..."))
        
        create_ok = 0
        create_err = 0

        for i, cartella_paz in enumerate(sottocartelle, 1):
            self.after(0, lambda val=int((i/totale)*100): self.progress.config(value=val))
            
            primo_dicom = cerca_primo_dicom(cartella_paz)
            if not primo_dicom:
                self.after(0, lambda cp=cartella_paz: self._log(f"⚠️ Saltata: {cp.name} (Nessun DICOM trovato)"))
                create_err += 1
                continue

            try:
                dati_json = estrai_metadati_per_json(primo_dicom)
                output_json = cartella_paz / "info_tac.json"
                
                with open(output_json, 'w', encoding='utf-8') as f:
                    json.dump(dati_json, f, indent=4, ensure_ascii=False)
                    
                self.after(0, lambda cp=cartella_paz: self._log(f"✅ {cp.name} -> info_tac.json creato"))
                create_ok += 1
            except Exception as e:
                self.after(0, lambda cp=cartella_paz, err=e: self._log(f"❌ Errore su {cp.name}: {err}"))
                create_err += 1

        self.after(0, lambda: self._log(f"\n🎉 Processo completato! ({create_ok} OK, {create_err} Errori/Saltate)"))
        self.after(0, lambda: messagebox.showinfo("Completato", "Generazione massiva terminata."))
        self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))

if __name__ == "__main__":
    app = AppGeneratoreJSONMassivo()
    app.mainloop()
