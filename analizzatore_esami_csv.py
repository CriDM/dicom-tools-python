import os
import csv
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

# pyrefly: ignore [missing-import]
import pydicom

def _safe_str(val):
    if val is None: return ""
    return str(val).replace('^', ' ').strip()

def formatta_data(d):
    if len(d) == 8:
        return f"{d[6:8]}/{d[4:6]}/{d[0:4]}"
    return d

def analizza_singola_cartella(cartella, cb_log):
    pazienti = {}
    
    for r, d, f in os.walk(cartella):
        for file in f:
            if file.lower().endswith(".dcm") or file.lower().startswith("im"):
                path = os.path.join(r, file)
                try:
                    ds = pydicom.dcmread(path, stop_before_pixels=True, force=True)
                    if 'PatientID' in ds and 'SeriesInstanceUID' in ds:
                        p_id = _safe_str(getattr(ds, 'PatientID', 'Sconosciuto'))
                        p_nome = _safe_str(getattr(ds, 'PatientName', 'Sconosciuto'))
                        study_uid = _safe_str(getattr(ds, 'StudyInstanceUID', 'Sconosciuto'))
                        
                        chiave = f"{p_id}_{study_uid}"
                        
                        if chiave not in pazienti:
                            data_esame = _safe_str(getattr(ds, 'StudyDate', ''))
                            pazienti[chiave] = {
                                "cartella": Path(cartella).name,
                                "nome": p_nome,
                                "id": p_id,
                                "data_esame": formatta_data(data_esame),
                                "serie": {}
                            }
                        
                        series_uid = _safe_str(getattr(ds, 'SeriesInstanceUID', ''))
                        series_desc = _safe_str(getattr(ds, 'SeriesDescription', 'Serie Sconosciuta'))
                        modality = _safe_str(getattr(ds, 'Modality', 'UNKNOWN'))
                        
                        if series_uid:
                            if series_uid not in pazienti[chiave]["serie"]:
                                pazienti[chiave]["serie"][series_uid] = {
                                    "desc": series_desc,
                                    "modality": modality,
                                    "count": 0
                                }
                            pazienti[chiave]["serie"][series_uid]["count"] += 1
                except Exception:
                    pass

    return pazienti

class AppAnalizzatoreSerie(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Analizzatore Esami Pazienti")
        self.geometry("600x450")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._cartella_input = tk.StringVar()
        self._file_csv = tk.StringVar(value=str(Path.cwd() / "riepilogo_esami.csv"))

        self._build_ui()

    def _build_ui(self):
        BG = "#1e1e2e"
        FG = "#cdd6f4"
        ACC = "#89b4fa"
        BTN_BG = "#313244"

        tk.Label(self, text="📋 Analisi Esami / Serie DICOM", font=("Arial", 16, "bold"), bg=BG, fg=ACC).pack(pady=15)

        frame_in = tk.LabelFrame(self, text=" Cartella Radice Pazienti ", bg=BG, fg=FG, padx=10, pady=10)
        frame_in.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_in, textvariable=self._cartella_input, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_in, text="Sfoglia", bg=ACC, fg="#1e1e2e", command=self._scegli_input).grid(row=0, column=1)

        frame_csv = tk.LabelFrame(self, text=" File CSV Destinazione ", bg=BG, fg=FG, padx=10, pady=10)
        frame_csv.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_csv, textvariable=self._file_csv, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_csv, text="Sfoglia", bg=ACC, fg="#1e1e2e", command=self._scegli_csv).grid(row=0, column=1)

        self.text_log = tk.Text(self, height=7, width=65, bg=BTN_BG, fg="#a6e3a1", font=("Courier", 9))
        self.text_log.pack(padx=20, pady=10)

        self.progress = ttk.Progressbar(self, length=560, mode="determinate")
        self.progress.pack(padx=20, pady=5)

        self.btn_avvia = tk.Button(self, text="🚀 Genera CSV Riepilogo", font=("Arial", 12, "bold"), bg="#a6e3a1", fg="#1e1e2e", command=self._avvia)
        self.btn_avvia.pack(pady=10)

    def _scegli_input(self):
        d = filedialog.askdirectory(title="Seleziona la cartella radice")
        if d: self._cartella_input.set(d)

    def _scegli_csv(self):
        f = filedialog.asksaveasfilename(title="Salva CSV", defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if f: self._file_csv.set(f)

    def _log(self, msg):
        self.text_log.insert(tk.END, msg + "\n")
        self.text_log.see(tk.END)

    def _avvia(self):
        in_dir = self._cartella_input.get().strip()
        csv_file = self._file_csv.get().strip()

        if not os.path.isdir(in_dir) or not csv_file:
            messagebox.showwarning("Attenzione", "Seleziona percorsi validi.")
            return

        self.btn_avvia.config(state=tk.DISABLED)
        self.text_log.delete(1.0, tk.END)
        self.progress["value"] = 0

        threading.Thread(target=self._elabora, args=(in_dir, csv_file), daemon=True).start()

    def _elabora(self, sorgente, file_csv):
        def cb_log(msg):
            self.after(0, lambda: self._log(msg))
            
        def cb_progress(idx, tot):
            pct = int((idx / tot) * 100) if tot else 0
            self.after(0, lambda: self.progress.config(value=pct))

        radice = Path(sorgente)
        sottocartelle = [d for d in radice.iterdir() if d.is_dir()]
        totale_cartelle = len(sottocartelle)
        
        if totale_cartelle == 0:
            self.after(0, lambda: messagebox.showinfo("Fine", "Nessuna sottocartella trovata."))
            self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))
            return
            
        cb_log(f"🔍 Trovate {totale_cartelle} cartelle da analizzare...")
        cb_log("Creazione file CSV in corso...")

        # Inizializza il file CSV
        intestazioni = ["Cartella", "Nome_Paziente", "ID_Paziente", "Data_Esame", "Esami_Trovati..."]
        try:
            with open(file_csv, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(intestazioni)
        except Exception as e:
            cb_log(f"❌ Errore creazione CSV: {e}")
            self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))
            return

        for i, cartella in enumerate(sottocartelle, 1):
            cb_progress(i, totale_cartelle)
            cb_log(f"\n📂 Analizzo cartella: {cartella.name}...")
            
            pazienti = analizza_singola_cartella(cartella, cb_log)
            
            if not pazienti:
                cb_log(f"⚠️ Nessun dato DICOM valido in {cartella.name}")
                continue
                
            # Appendiamo i dati trovati nel CSV in tempo reale
            try:
                with open(file_csv, 'a', newline='', encoding='utf-8') as f:
                    writer = csv.writer(f)
                    for p in pazienti.values():
                        riga = [p["cartella"], p["nome"], p["id"], p["data_esame"]]
                        
                        esami_formattati = []
                        for dati_serie in p["serie"].values():
                            mod = dati_serie["modality"]
                            desc = dati_serie["desc"]
                            cnt = dati_serie["count"]
                            esami_formattati.append(f"[{mod}] {desc} ({cnt} file)")
                        
                        riga.extend(esami_formattati)
                        writer.writerow(riga)
                        cb_log(f"✅ Dati appesi al CSV per: {p['nome']} (Trovati {len(esami_formattati)} esami)")
            except Exception as e:
                cb_log(f"❌ Errore append CSV su cartella {cartella.name}: {e}")

        cb_log(f"\n🎉 Processo completato! Il CSV è aggiornato in tempo reale.")
        self.after(0, lambda: messagebox.showinfo("Completato", "Analisi cartelle terminata!"))
        self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))

if __name__ == "__main__":
    app = AppAnalizzatoreSerie()
    app.mainloop()
