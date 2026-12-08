import os
import json
import csv
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

# Importiamo le funzioni di estrazione e le costanti dall'anonimizzatore 
# per non ripetere il codice
import anonimizzatore as an

# Rimuoviamo ID_Anonimo dai campi del CSV per questo estrattore
CAMPI_CSV_ESTRATTORE = [c for c in an.CAMPI_CSV if c != "ID_Anonimo"]

def estrai_cartella(cartella_sorgente, file_registro_csv, callback_log):
    cartella_sorgente = Path(cartella_sorgente)
    
    riga_csv = None
    json_path = cartella_sorgente / "info_tac.json"
    
    # 1. Prova prima con il JSON (se già generato)
    if json_path.exists():
        try:
            with open(json_path, 'r', encoding='utf-8') as f:
                dati_json = json.load(f)
            # Chiamiamo la funzione di anonimizzatore passando "" per id_anonimo
            riga_csv = an.appiattisci_json(dati_json, "", cartella_sorgente.name)
        except Exception as e:
            callback_log(f"⚠️ Errore lettura JSON in {cartella_sorgente.name}: {e}")

    # 2. Se il JSON manca o fallisce, cerca il primo file DICOM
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
            callback_log(f"ℹ️ {cartella_sorgente.name}: Recupero metadati dal file DICOM...")
            # Chiamiamo la funzione di anonimizzatore passando "" per id_anonimo
            riga_csv = an.estrai_metadati_da_dicom(primo_dicom, "", cartella_sorgente.name)
            
            # Conta i file per 'acquisizione_numero_immagini'
            conteggio = sum(1 for root, _, files in os.walk(cartella_sorgente) for f in files if f.lower().endswith('.dcm'))
            riga_csv["acquisizione_numero_immagini"] = str(conteggio)
        else:
            callback_log(f"⚠️ Saltata: {cartella_sorgente.name} (Nessun JSON e nessun DICOM trovato)")
            return False

    # Rimuoviamo il campo ID_Anonimo visto che non serve qui
    if "ID_Anonimo" in riga_csv:
        del riga_csv["ID_Anonimo"]

    # Scrittura nel CSV (garantendo l'ordine esatto delle colonne)
    csv_esiste = Path(file_registro_csv).exists()
    with open(file_registro_csv, 'a', newline='', encoding='utf-8') as f_csv:
        writer = csv.DictWriter(f_csv, fieldnames=CAMPI_CSV_ESTRATTORE)
        if not csv_esiste:
            writer.writeheader()
        writer.writerow(riga_csv)
    
    callback_log(f"✅ {cartella_sorgente.name} -> Dati estratti con successo")
    return True

class AppEstrattoreCSV(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Estrattore Dati in CSV")
        self.geometry("600x480")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._cartella_input = tk.StringVar()
        self._file_csv = tk.StringVar(value=str(Path.cwd() / "estrazione_dati.csv"))

        self._build_ui()

    def _build_ui(self):
        BG = "#1e1e2e"
        FG = "#cdd6f4"
        ACC = "#cba6f7"
        BTN_BG = "#313244"

        tk.Label(self, text="📊 Estrazione Metadati su CSV", font=("Arial", 16, "bold"), bg=BG, fg=ACC).pack(pady=15)

        frame_in = tk.LabelFrame(self, text=" Cartella Radice Pazienti ", bg=BG, fg=FG, padx=10, pady=10)
        frame_in.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_in, textvariable=self._cartella_input, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_in, text="Sfoglia", bg=ACC, command=self._scegli_input).grid(row=0, column=1)

        frame_csv = tk.LabelFrame(self, text=" File CSV di Destinazione ", bg=BG, fg=FG, padx=10, pady=10)
        frame_csv.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_csv, textvariable=self._file_csv, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_csv, text="Sfoglia", bg=ACC, command=self._scegli_csv).grid(row=0, column=1)

        self.text_log = tk.Text(self, height=8, width=65, bg=BTN_BG, fg="#a6e3a1", font=("Courier", 9))
        self.text_log.pack(padx=20, pady=10)

        self.progress = ttk.Progressbar(self, length=560, mode="determinate")
        self.progress.pack(padx=20, pady=5)

        self.btn_avvia = tk.Button(self, text="🚀 Avvia Estrazione", font=("Arial", 12, "bold"), bg="#a6e3a1", fg="#1e1e2e", command=self._avvia_processo)
        self.btn_avvia.pack(pady=10)

    def _scegli_input(self):
        d = filedialog.askdirectory(title="Seleziona la cartella radice")
        if d: self._cartella_input.set(d)

    def _scegli_csv(self):
        f = filedialog.asksaveasfilename(title="Salva CSV", defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if f: self._file_csv.set(f)

    def _log(self, messaggio):
        self.text_log.insert(tk.END, messaggio + "\n")
        self.text_log.see(tk.END)

    def _avvia_processo(self):
        in_dir = self._cartella_input.get().strip()
        csv_file = self._file_csv.get().strip()

        if not os.path.isdir(in_dir) or not csv_file:
            messagebox.showwarning("Attenzione", "Compila tutti i campi validi.")
            return

        self.btn_avvia.config(state=tk.DISABLED)
        self.text_log.delete(1.0, tk.END)
        self.progress["value"] = 0

        threading.Thread(target=self._esegui_batch, args=(in_dir, csv_file), daemon=True).start()

    def _esegui_batch(self, radice_input, file_csv):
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
            
            try:
                success = estrai_cartella(
                    cartella_sorgente=cartella_paz,
                    file_registro_csv=file_csv,
                    callback_log=lambda msg: self.after(0, lambda m=msg: self._log(m))
                )
                if success:
                    create_ok += 1
                else:
                    create_err += 1
            except Exception as e:
                self.after(0, lambda m=f"❌ Errore critico su {cartella_paz.name}: {e}": self._log(m))
                create_err += 1

        self.after(0, lambda: self._log(f"\n🎉 Processo completato! ({create_ok} OK, {create_err} Errori/Saltate)"))
        self.after(0, lambda: messagebox.showinfo("Completato", "Estrazione dati terminata."))
        self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))

if __name__ == "__main__":
    app = AppEstrattoreCSV()
    app.mainloop()
