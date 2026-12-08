import os
import json
import csv
import uuid
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from datetime import datetime

# pyrefly: ignore [missing-import]
import pydicom

# Struttura fissa delle colonne CSV per garantire uniformità tra cartelle con/senza JSON
CAMPI_CSV = [
    "ID_Anonimo",
    "paziente_nome", "paziente_id", "paziente_data_nascita", "paziente_sesso",
    "studio_uid", "studio_id", "accession_number", "studio_data", "studio_ora", "studio_descrizione", "studio_modalita",
    "acquisizione_data", "acquisizione_ora", "creazione_cd_data",
    "acquisizione_numero_immagini", "acquisizione_spessore_fetta_mm", "acquisizione_kv", "acquisizione_mas", "acquisizione_fov_mm", "acquisizione_dimensione_matrice", "acquisizione_pixel_spacing_mm",
    "scanner_produttore", "scanner_modello", "scanner_istituzione", "scanner_medico",
    "estrazione_estratto_il", "estrazione_cartella"
]

def _safe_str(val):
    """Pulisce le stringhe DICOM dai caret ^ e spazi vuoti"""
    if val is None: return ""
    return str(val).replace('^', ' ').strip()

def estrai_metadati_da_dicom(percorso_dicom, id_anonimo, nome_cartella):
    """Legge l'header del DICOM per popolare la riga CSV se manca il JSON."""
    riga = {chiave: "" for chiave in CAMPI_CSV}
    riga["ID_Anonimo"] = id_anonimo
    riga["estrazione_cartella"] = nome_cartella
    riga["estrazione_estratto_il"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    
    try:
        ds = pydicom.dcmread(percorso_dicom, stop_before_pixels=True, force=True)
        
        riga["paziente_nome"] = _safe_str(getattr(ds, "PatientName", ""))
        riga["paziente_id"] = _safe_str(getattr(ds, "PatientID", ""))
        riga["paziente_data_nascita"] = _safe_str(getattr(ds, "PatientBirthDate", ""))
        riga["paziente_sesso"] = _safe_str(getattr(ds, "PatientSex", ""))
        
        riga["studio_uid"] = _safe_str(getattr(ds, "StudyInstanceUID", ""))
        riga["studio_id"] = _safe_str(getattr(ds, "StudyID", ""))
        riga["accession_number"] = _safe_str(getattr(ds, "AccessionNumber", ""))
        riga["studio_data"] = _safe_str(getattr(ds, "StudyDate", ""))
        riga["studio_ora"] = _safe_str(getattr(ds, "StudyTime", ""))
        riga["studio_descrizione"] = _safe_str(getattr(ds, "StudyDescription", ""))
        riga["studio_modalita"] = _safe_str(getattr(ds, "Modality", ""))
        
        riga["scanner_produttore"] = _safe_str(getattr(ds, "Manufacturer", ""))
        riga["scanner_modello"] = _safe_str(getattr(ds, "ManufacturerModelName", ""))
        riga["scanner_istituzione"] = _safe_str(getattr(ds, "InstitutionName", ""))
        riga["scanner_medico"] = _safe_str(getattr(ds, "ReferringPhysicianName", ""))
        
        if hasattr(ds, "SliceThickness"): riga["acquisizione_spessore_fetta_mm"] = _safe_str(ds.SliceThickness)
        if hasattr(ds, "KVP"): riga["acquisizione_kv"] = _safe_str(ds.KVP)
        if hasattr(ds, "Exposure"): riga["acquisizione_mas"] = _safe_str(ds.Exposure)
        if hasattr(ds, "ReconstructionDiameter"): riga["acquisizione_fov_mm"] = _safe_str(ds.ReconstructionDiameter)
        
        # Nuovi campi per data esecuzione e creazione CD
        riga["acquisizione_data"] = _safe_str(getattr(ds, "AcquisitionDate", ""))
        riga["acquisizione_ora"] = _safe_str(getattr(ds, "AcquisitionTime", ""))
        riga["creazione_cd_data"] = _safe_str(getattr(ds, "InstanceCreationDate", ""))
        
        if hasattr(ds, "Rows") and hasattr(ds, "Columns"):
            riga["acquisizione_dimensione_matrice"] = f"{ds.Rows}x{ds.Columns}"
            
        if hasattr(ds, "PixelSpacing"):
            try: riga["acquisizione_pixel_spacing_mm"] = f"{float(ds.PixelSpacing[0]):.3f} x {float(ds.PixelSpacing[1]):.3f}"
            except: pass
            
    except Exception:
        pass
        
    return riga

def appiattisci_json(dati_json, id_anonimo):
    """Legge da info_tac.json e mappa sui campi CSV prefissati."""
    riga = {chiave: "" for chiave in CAMPI_CSV}
    riga["ID_Anonimo"] = id_anonimo
    
    info_studio = dati_json.get("info_studio", {})
    for sezione, campi in info_studio.items():
        for chiave, valore in campi.items():
            nome_colonna = f"{sezione}_{chiave}"
            if nome_colonna in riga:
                riga[nome_colonna] = valore
    return riga

def anonimizza_cartella(cartella_sorgente, cartella_destinazione_base, file_registro_csv, callback_log):
    cartella_sorgente = Path(cartella_sorgente)
    cartella_destinazione_base = Path(cartella_destinazione_base)
    
    id_anonimo = f"ANON_{uuid.uuid4().hex[:8].upper()}"
    
    # --- STRATEGIA DI LETTURA METADATI ---
    riga_csv = None
    json_path = cartella_sorgente / "info_tac.json"
    
    # 1. Prova prima con il JSON (più veloce)
    if json_path.exists():
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                dati_json = json.load(f)
            riga_csv = appiattisci_json(dati_json, id_anonimo)
        except Exception as e:
            callback_log(f"⚠️ Errore lettura JSON in {cartella_sorgente.name}: {e}")

    # 2. Se il JSON manca o fallisce, cerca il primo file DICOM (Fallback)
    if not riga_csv:
        primo_dicom = None
        for root, _, files in os.walk(cartella_sorgente):
            for f in files:
                if f.lower().endswith(".dcm"):
                    primo_dicom = Path(root) / f
                    break
            if primo_dicom:
                break
                
        if primo_dicom:
            callback_log(f"ℹ️ {cartella_sorgente.name}: Recupero metadati direttamente dal file DICOM...")
            riga_csv = estrai_metadati_da_dicom(primo_dicom, id_anonimo, cartella_sorgente.name)
        else:
            callback_log(f"⚠️ Saltata: {cartella_sorgente.name} (Nessun JSON e nessun DICOM trovato)")
            return False

    # Creazione cartella output anonima
    cartella_anonima = cartella_destinazione_base / id_anonimo
    cartella_anonima.mkdir(parents=True, exist_ok=True)

    # Scrittura nel CSV (garantendo l'ordine esatto delle colonne)
    csv_esiste = Path(file_registro_csv).exists()
    with open(file_registro_csv, 'a', newline='', encoding='utf-8') as f_csv:
        writer = csv.DictWriter(f_csv, fieldnames=CAMPI_CSV)
        if not csv_esiste:
            writer.writeheader()
        writer.writerow(riga_csv)
    
    # --- PROCESSO DI ANONIMIZZAZIONE ---
    file_processati = 0
    
    # Lista di Tag DICOM sensibili da svuotare per garantire l'anonimato
    tag_da_svuotare = [
        "PatientBirthDate", "PatientSex", "PatientAge", "PatientWeight", "PatientSize",
        "PatientAddress", "OtherPatientIDs", "OtherPatientNames", 
        "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName",
        "ReferringPhysicianName", "PerformingPhysicianName", "OperatorsName",
        "NameOfPhysiciansReadingStudy", "PhysiciansOfRecord",
        "StudyID", "AccessionNumber", "StudyDate", "StudyTime"
    ]

    for root, _, files in os.walk(cartella_sorgente):
        for file in files:
            if file.lower().endswith(".dcm"):
                percorso_file = Path(root) / file
                try:
                    ds = pydicom.dcmread(percorso_file)
                    
                    # 1. Sovrascriviamo le chiavi principali con l'ID univoco
                    ds.PatientName = id_anonimo
                    ds.PatientID = id_anonimo
                    
                    # 2. Svuotiamo tutti i tag sensibili (senza cancellarli per non rompere il file)
                    for tag in tag_da_svuotare:
                        if tag in ds:
                            ds.data_element(tag).value = ""
                            
                    dest_file = cartella_anonima / file
                    ds.save_as(dest_file)
                    file_processati += 1
                    
                except Exception as e:
                    callback_log(f"Errore su {file}: {e}")

    # Aggiorna il log
    if file_processati > 0 and riga_csv.get("acquisizione_numero_immagini", "") == "":
        callback_log(f"✅ {cartella_sorgente.name} -> {id_anonimo} ({file_processati} file)")
    else:
        callback_log(f"✅ {cartella_sorgente.name} -> {id_anonimo} ({file_processati} file)")
        
    return True

# ─── Interfaccia Grafica ──────────────────────────────────────────────────────

class AppAnonimizzatore(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Anonimizzatore TAC Massivo")
        self.geometry("600x550")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._cartella_input = tk.StringVar()
        self._cartella_output = tk.StringVar()
        self._file_csv = tk.StringVar(value=str(Path.cwd() / "registro_associazioni.csv"))

        self._build_ui()

    def _build_ui(self):
        BG = "#1e1e2e"
        FG = "#cdd6f4"
        ACC = "#89b4fa"
        BTN_BG = "#313244"

        tk.Label(self, text="🛡️ Anonimizzazione DICOM Massiva", font=("Arial", 16, "bold"), bg=BG, fg=ACC).pack(pady=15)

        frame_in = tk.LabelFrame(self, text=" Cartella Radice Pazienti (Sorgente) ", bg=BG, fg=FG, padx=10, pady=10)
        frame_in.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_in, textvariable=self._cartella_input, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_in, text="Sfoglia", bg=ACC, command=self._scegli_input).grid(row=0, column=1)

        frame_out = tk.LabelFrame(self, text=" Cartella Destinazione (Anonimizzata) ", bg=BG, fg=FG, padx=10, pady=10)
        frame_out.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_out, textvariable=self._cartella_output, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_out, text="Sfoglia", bg=ACC, command=self._scegli_output).grid(row=0, column=1)

        frame_csv = tk.LabelFrame(self, text=" File CSV di Registro (Privato) ", bg=BG, fg=FG, padx=10, pady=10)
        frame_csv.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_csv, textvariable=self._file_csv, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_csv, text="Sfoglia", bg=ACC, command=self._scegli_csv).grid(row=0, column=1)

        self.text_log = tk.Text(self, height=8, width=65, bg=BTN_BG, fg="#a6e3a1", font=("Courier", 9))
        self.text_log.pack(padx=20, pady=10)

        self.progress = ttk.Progressbar(self, length=560, mode="determinate")
        self.progress.pack(padx=20, pady=5)

        self.btn_avvia = tk.Button(self, text="🚀 Avvia Anonimizzazione", font=("Arial", 12, "bold"), bg="#a6e3a1", fg="#1e1e2e", command=self._avvia_processo)
        self.btn_avvia.pack(pady=10)

    def _scegli_input(self):
        d = filedialog.askdirectory(title="Seleziona la cartella radice")
        if d: self._cartella_input.set(d)

    def _scegli_output(self):
        d = filedialog.askdirectory(title="Seleziona la cartella di destinazione")
        if d: self._cartella_output.set(d)

    def _scegli_csv(self):
        f = filedialog.asksaveasfilename(title="Salva CSV", defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if f: self._file_csv.set(f)

    def _log(self, messaggio):
        self.text_log.insert(tk.END, messaggio + "\n")
        self.text_log.see(tk.END)

    def _avvia_processo(self):
        in_dir = self._cartella_input.get().strip()
        out_dir = self._cartella_output.get().strip()
        csv_file = self._file_csv.get().strip()

        if not os.path.isdir(in_dir) or not out_dir or not csv_file:
            messagebox.showwarning("Attenzione", "Compila tutti i campi.")
            return

        self.btn_avvia.config(state=tk.DISABLED)
        self.text_log.delete(1.0, tk.END)
        self.progress["value"] = 0

        threading.Thread(target=self._esegui_batch, args=(in_dir, out_dir, csv_file), daemon=True).start()

    def _esegui_batch(self, radice_input, cartella_output, file_csv):
        radice = Path(radice_input)
        
        sottocartelle = [d for d in radice.iterdir() if d.is_dir()]
        totale = len(sottocartelle)
        
        if totale == 0:
            self.after(0, lambda: self._log("❌ Nessuna cartella trovata."))
            self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))
            return

        self.after(0, lambda: self._log(f"🔍 Trovate {totale} cartelle da elaborare..."))
        
        for i, cartella_paz in enumerate(sottocartelle, 1):
            self.after(0, lambda val=int((i/totale)*100): self.progress.config(value=val))
            anonimizza_cartella(
                cartella_sorgente=cartella_paz,
                cartella_destinazione_base=cartella_output,
                file_registro_csv=file_csv,
                callback_log=lambda msg: self.after(0, lambda m=msg: self._log(m))
            )

        self.after(0, lambda: self._log("\n🎉 Processo completato!"))
        self.after(0, lambda: messagebox.showinfo("Completato", "Anonimizzazione massiva terminata."))
        self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))

if __name__ == "__main__":
    app = AppAnonimizzatore()
    app.mainloop()