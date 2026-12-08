"""
unificatore_esami.py
Legge tutti i file riepilogo_esami-*.csv presenti in una cartella,
li unisce in un unico CSV pivot dove:
  - ogni RIGA  = un paziente (ID_Paziente + Data_Esame come chiave)
  - ogni COLONNA = un tipo di serie unica trovata in tutti i file
  - ogni CELLA  = numero di file di quella serie per quel paziente (o "-" se assente)
  - La colonna "Tipo" indica da quale file proviene il dato (il suffisso del nome CSV)
"""

import os
import re
import csv
import glob
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path
from collections import defaultdict

# --- Parsing -------------------------------------------------------------

def parse_esami_da_cella(cella: str) -> dict:
    """
    Dato il contenuto di una cella tipo:
      '[CT] CCTA and Aorta (960 file),[CT] Scout (2 file)'
    restituisce un dizionario  {nome_serie: n_file}  aggregando serie con stesso nome.
    Il nome viene normalizzato (minuscolo + strip) per il raggruppamento.
    """
    risultato = defaultdict(int)
    if not cella or cella.strip() == "":
        return risultato

    # Ogni esame ha la forma  [MOD] Descrizione (N file)
    # Le virgole all'interno di nomi con virgole sono già protette da CSV,
    # ma qui lavoriamo sul contenuto già splittato dal reader.
    pattern = re.compile(r'\[(\w+)\]\s*(.*?)\s*\((\d+)\s*file\)', re.IGNORECASE)

    for m in pattern.finditer(cella):
        modalita = m.group(1).upper()
        descrizione = m.group(2).strip()
        n_file = int(m.group(3))
        # Chiave normalizzata per il pivot: "[MOD] Descrizione"
        chiave = f"[{modalita}] {descrizione}"
        risultato[chiave] += n_file

    return risultato


def tipo_da_nome_file(nome_file: str) -> str:
    """
    Estrae il tipo dal nome del file, es.:
      riepilogo_esami-as_lf-hg.csv  →  as_lf-hg
    """
    stem = Path(nome_file).stem             # 'riepilogo_esami-as_lf-hg'
    idx = stem.find('-')
    if idx == -1:
        return stem
    return stem[idx + 1:]                   # 'as_lf-hg'


def leggi_csv_riepilogo(percorso: str) -> list[dict]:
    """
    Legge un file riepilogo_esami-*.csv e restituisce una lista di dict:
      {
        'tipo':         str,
        'cartella':     str,
        'nome':         str,
        'id_paziente':  str,
        'data_esame':   str,
        'esami':        {serie_norm: n_file}
      }
    """
    tipo = tipo_da_nome_file(percorso)
    righe = []

    with open(percorso, newline='', encoding='utf-8-sig') as f:
        reader = csv.reader(f)
        intestazione = next(reader, None)   # saltiamo l'header
        if intestazione is None:
            return righe

        for riga in reader:
            if not riga or all(c.strip() == '' for c in riga):
                continue

            cartella    = riga[0] if len(riga) > 0 else ''
            nome        = riga[1] if len(riga) > 1 else ''
            id_paz      = riga[2] if len(riga) > 2 else ''
            data_esame  = riga[3] if len(riga) > 3 else ''

            # Tutto ciò che segue la colonna Data_Esame sono esami
            esami_raw = ','.join(riga[4:])  # riuniamo le celle per il parser
            esami = parse_esami_da_cella(esami_raw)

            righe.append({
                'tipo':         tipo,
                'cartella':     cartella,
                'nome':         nome,
                'id_paziente':  id_paz,
                'data_esame':   data_esame,
                'esami':        esami,
            })

    return righe


# --- Costruzione pivot ---------------------------------------------------

def costruisci_pivot(tutte_le_righe: list[dict]) -> tuple[list, list[dict]]:
    """
    Dato l'elenco piatto di righe, costruisce:
      - colonne_serie: lista ordinata di tutte le serie uniche trovate
      - pivot_righe  : lista di dict pronti per essere scritti nel CSV
    
    La chiave univoca di ogni riga del pivot è (ID_Paziente, Data_Esame).
    Se lo stesso paziente compare in più file (tipo), viene accumulato.
    """

    # Raccoglie tutte le serie uniche
    tutte_serie = set()
    for r in tutte_le_righe:
        tutte_serie.update(r['esami'].keys())

    # Ordina le serie: prima per modalità, poi alfabeticamente
    def sort_key(s):
        mod = s[1:s.index(']')] if ']' in s else ''
        return (mod, s)

    colonne_serie = sorted(tutte_serie, key=sort_key)

    # Raggruppa per (ID_Paziente, Data_Esame)
    # Ogni paziente avrà: nome, cartelle (lista), tipi (lista), esami (dict accumulato)
    pazienti: dict[tuple, dict] = {}

    for r in tutte_le_righe:
        chiave = (r['id_paziente'], r['data_esame'])

        if chiave not in pazienti:
            pazienti[chiave] = {
                'id_paziente':  r['id_paziente'],
                'nome':         r['nome'],
                'data_esame':   r['data_esame'],
                'tipi':         [],
                'cartelle':     [],
                'esami':        defaultdict(int),
            }

        p = pazienti[chiave]
        if r['tipo'] not in p['tipi']:
            p['tipi'].append(r['tipo'])
        if r['cartella'] not in p['cartelle']:
            p['cartelle'].append(r['cartella'])

        # Accumula il numero di file per ogni serie
        for serie, n in r['esami'].items():
            p['esami'][serie] += n

    # --- Gruppi aggregati ------------------------------------------------
    # ASSUNZIONI PER LA CLASSIFICAZIONE E PULIZIA DEI DATI:
    # 1. I referti generati dai software (TAVIReport, VAReport, ECG Report, ecc.) 
    #    contengono nel nome la data e l'ora esatta di generazione 
    #    (es. "VAReport_20250109_18h20m55s").
    # 2. Questo causa la creazione di migliaia di colonne uniche (una per ogni 
    #    singolo secondo in cui è stato salvato il referto), rendendo il dataset 
    #    illeggibile, quasi interamente vuoto e impossibile da analizzare 
    #    tramite algoritmi di classificazione.
    # 3. Dal punto di vista clinico/analitico, non ci interessa il secondo esatto 
    #    di salvataggio, ma ci interessa sapere "Quanti referti di tipo VA o TAVI 
    #    ha generato questo paziente durante l'esame odierno?".
    # 4. Soluzione: Aggreghiamo tutti i report simili in un'unica colonna cumulativa 
    #    "NOME_GRUPPO (tot)", che somma i file, e scartiamo le singole colonne con 
    #    i timestamp per mantenere il CSV compatto e pronto per il machine learning.
    
    # Definisce pattern (regex) per raggruppare serie con data nel nome
    GRUPPI_AGGREGATI = [
        ('TAVIReport (tot)',  re.compile(r'TAVIReport_\d', re.IGNORECASE)),
        ('VAReport (tot)',    re.compile(r'VAReport_\d',   re.IGNORECASE)),
        ('ECG Report (tot)', re.compile(r'^ECG Report$',  re.IGNORECASE)),
        ('Dose Report (tot)',re.compile(r'^Dose Report$',  re.IGNORECASE)),
        ('Smart Prep (tot)', re.compile(r'Smart Prep (Series|Screen Save)', re.IGNORECASE)),
    ]

    # Calcola per ogni paziente i totali dei gruppi
    serie_da_rimuovere = set()
    for p in pazienti.values():
        p['gruppi'] = defaultdict(int)
        for serie, n in p['esami'].items():
            # Prendiamo solo la parte descrittiva (senza "[MOD] ")
            desc = re.sub(r'^\[\w+\]\s*', '', serie)
            for nome_gruppo, pattern in GRUPPI_AGGREGATI:
                if pattern.search(desc):
                    p['gruppi'][nome_gruppo] += n
                    serie_da_rimuovere.add(serie)
                    break

    # Rimuoviamo le serie aggregate dall'elenco delle singole colonne
    colonne_serie = [s for s in colonne_serie if s not in serie_da_rimuovere]

    # Costruisce le colonne aggregate (solo quelle effettivamente usate)
    colonne_aggregate = [g[0] for g in GRUPPI_AGGREGATI
                         if any(p['gruppi'].get(g[0], 0) > 0 for p in pazienti.values())]

    # Costruisce le righe del CSV pivot
    pivot_righe = []
    for p in sorted(pazienti.values(), key=lambda x: (x['nome'], x['data_esame'])):
        riga = {
            'Nome_Paziente': p['nome'],
            'ID_Paziente':   p['id_paziente'],
            'Data_Esame':    p['data_esame'],
            'Tipo':          ' | '.join(p['tipi']),
            'Cartelle':      ' | '.join(p['cartelle']),
        }
        # Colonne aggregate (TAVIReport tot, VAReport tot, ecc.)
        for nome_gruppo in colonne_aggregate:
            n = p['gruppi'].get(nome_gruppo, 0)
            riga[nome_gruppo] = str(n) if n > 0 else '-'
        # Colonne singole per data
        for serie in colonne_serie:
            n = p['esami'].get(serie, 0)
            riga[serie] = str(n) if n > 0 else '-'
        pivot_righe.append(riga)

    return colonne_aggregate, colonne_serie, pivot_righe


# --- GUI ----------------------------------------------------------------

class AppUnificatore(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Unificatore Riepilogo Esami")
        self.geometry("620x420")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._cartella_input = tk.StringVar()
        self._file_output = tk.StringVar(value=str(Path.home() / "Desktop" / "tesi" / "pivot_esami.csv"))

        self._build_ui()

    def _build_ui(self):
        BG     = "#1e1e2e"
        FG     = "#cdd6f4"
        ACC    = "#f38ba8"
        BTN_BG = "#313244"

        tk.Label(self, text="🔗 Unificatore Pivot Esami", font=("Arial", 16, "bold"),
                 bg=BG, fg=ACC).pack(pady=15)

        frame_in = tk.LabelFrame(self, text=" Cartella con i file riepilogo_esami-*.csv ",
                                 bg=BG, fg=FG, padx=10, pady=10)
        frame_in.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_in, textvariable=self._cartella_input, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_in, text="Sfoglia", bg=ACC, fg="#1e1e2e",
                  command=self._scegli_input).grid(row=0, column=1)

        frame_out = tk.LabelFrame(self, text=" File CSV di Output ",
                                  bg=BG, fg=FG, padx=10, pady=10)
        frame_out.pack(fill="x", padx=20, pady=5)
        tk.Entry(frame_out, textvariable=self._file_output, width=50, bg=BTN_BG, fg=FG).grid(row=0, column=0, padx=5)
        tk.Button(frame_out, text="Sfoglia", bg=ACC, fg="#1e1e2e",
                  command=self._scegli_output).grid(row=0, column=1)

        self.text_log = tk.Text(self, height=7, width=68, bg=BTN_BG, fg="#a6e3a1",
                                font=("Courier", 9))
        self.text_log.pack(padx=20, pady=10)

        self.progress = ttk.Progressbar(self, length=580, mode="determinate")
        self.progress.pack(padx=20, pady=4)

        self.btn_avvia = tk.Button(self, text="🚀 Genera Pivot CSV",
                                   font=("Arial", 12, "bold"), bg="#a6e3a1", fg="#1e1e2e",
                                   command=self._avvia)
        self.btn_avvia.pack(pady=10)

    def _scegli_input(self):
        d = filedialog.askdirectory(title="Seleziona la cartella con i file riepilogo_esami-*.csv")
        if d:
            self._cartella_input.set(d)

    def _scegli_output(self):
        f = filedialog.asksaveasfilename(title="Salva CSV pivot", defaultextension=".csv",
                                         filetypes=[("CSV", "*.csv")])
        if f:
            self._file_output.set(f)

    def _log(self, msg):
        self.text_log.insert(tk.END, msg + "\n")
        self.text_log.see(tk.END)
        self.update_idletasks()

    def _avvia(self):
        cartella = self._cartella_input.get().strip()
        output   = self._file_output.get().strip()

        if not os.path.isdir(cartella) or not output:
            messagebox.showwarning("Attenzione", "Seleziona percorsi validi.")
            return

        self.btn_avvia.config(state=tk.DISABLED)
        self.text_log.delete(1.0, tk.END)
        self.progress["value"] = 0

        # Trova i file riepilogo
        pattern = os.path.join(cartella, "riepilogo_esami-*.csv")
        file_csv = sorted(glob.glob(pattern))

        if not file_csv:
            messagebox.showwarning("Attenzione",
                                   "Nessun file riepilogo_esami-*.csv trovato nella cartella selezionata.")
            self.btn_avvia.config(state=tk.NORMAL)
            return

        self._log(f"📂 Trovati {len(file_csv)} file da unire:")
        for fc in file_csv:
            self._log(f"   • {Path(fc).name}  →  tipo: {tipo_da_nome_file(fc)}")

        # Leggi tutti i file
        tutte_le_righe = []
        for i, fc in enumerate(file_csv, 1):
            self._log(f"\n⏳ Lettura {Path(fc).name}...")
            righe = leggi_csv_riepilogo(fc)
            self._log(f"   {len(righe)} pazienti/righe trovate.")
            tutte_le_righe.extend(righe)
            self.progress["value"] = int(i / len(file_csv) * 50)

        self._log(f"\n🔀 Costruzione pivot ({len(tutte_le_righe)} righe totali)...")
        colonne_aggregate, colonne_serie, pivot_righe = costruisci_pivot(tutte_le_righe)
        self._log(f"   Pazienti unici: {len(pivot_righe)}")
        self._log(f"   Colonne aggregate: {len(colonne_aggregate)} | Serie per data: {len(colonne_serie)}")
        self.progress["value"] = 75

        # Scrivi il CSV: prima le colonne aggregate, poi quelle per data
        intestazioni = ["Nome_Paziente", "ID_Paziente", "Data_Esame", "Tipo", "Cartelle"]
        intestazioni += colonne_aggregate
        intestazioni += colonne_serie
        try:
            with open(output, 'w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=intestazioni, extrasaction='ignore')
                writer.writeheader()
                writer.writerows(pivot_righe)

            self.progress["value"] = 100
            self._log(f"\n✅ Salvato: {output}")
            self._log(f"   Righe: {len(pivot_righe)}  |  Aggregate: {len(colonne_aggregate)}  |  Serie per data: {len(colonne_serie)}")
            messagebox.showinfo("Completato",
                                f"Pivot CSV generato!\n\n"
                                f"Pazienti: {len(pivot_righe)}\n"
                                f"Colonne aggregate: {len(colonne_aggregate)}\n"
                                f"Serie distinte per data: {len(colonne_serie)}\n\n"
                                f"File: {output}")
        except Exception as e:
            self._log(f"❌ Errore scrittura: {e}")
            messagebox.showerror("Errore", str(e))

        self.btn_avvia.config(state=tk.NORMAL)


if __name__ == "__main__":
    app = AppUnificatore()
    app.mainloop()
