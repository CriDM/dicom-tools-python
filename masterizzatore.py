import os
import re
import json
import shutil
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from datetime import datetime
from pathlib import Path
import threading

# pyrefly: ignore [missing-import]
import pydicom


# ─── Costanti ────────────────────────────────────────────────────────────────

PAZIENTI_ROOT = Path(__file__).parent.parent / "pazienti"   # ../pazienti rispetto allo script
PAZIENTI_ROOT.mkdir(parents=True, exist_ok=True)

# Tag DICOM di interesse (nome leggibile → keyword pydicom)
TAG_META = {
    "paziente_nome":          "PatientName",
    "paziente_id":            "PatientID",
    "paziente_data_nascita":  "PatientBirthDate",
    "paziente_sesso":         "PatientSex",
    "studio_uid":             "StudyInstanceUID",
    "studio_id":              "StudyID",
    "accession_number":       "AccessionNumber",
    "studio_data":            "StudyDate",
    "studio_ora":             "StudyTime",
    "descrizione_studio":     "StudyDescription",
    "modalita":               "Modality",
    "istituzione":            "InstitutionName",
    "medico":                 "ReferringPhysicianName",
    "serie_numero":           "SeriesNumber",
    "serie_descrizione":      "SeriesDescription",
    "numero_immagini":        None,   # calcolato a parte
    "acquisizione_data":      "AcquisitionDate",
    "acquisizione_ora":       "AcquisitionTime",
    "creazione_cd_data":      "InstanceCreationDate",
    "spessore_fetta_mm":      "SliceThickness",
    "kv":                     "KVP",
    "mas":                    "Exposure",
    "fov_mm":                 "ReconstructionDiameter",
    "dimensione_matrice":     None,   # calcolato
    "pixel_spacing_mm":       "PixelSpacing",
    "produttore":             "Manufacturer",
    "modello_scanner":        "ManufacturerModelName",
}


# ─── Utility ──────────────────────────────────────────────────────────────────

def _safe_str(value) -> str:
    """Converte un valore DICOM in stringa pulita."""
    if value is None:
        return ""
    s = str(value).strip()
    s = s.replace("^", " ").strip()
    return s


def _sanifica_path(nome: str) -> str:
    """Rimuove caratteri non consentiti nei nomi di cartella/file."""
    nome = nome.strip()
    nome = re.sub(r'[\\/:*?"<>|]', "_", nome)
    nome = re.sub(r'\s+', "_", nome)
    return nome or "Sconosciuto"


def _leggi_primo_dcm(filepath: str):
    """Legge solo l'header DICOM (senza pixel) di un file."""
    try:
        return pydicom.dcmread(filepath, stop_before_pixels=True, force=True)
    except Exception:
        return None


def _e_dicom(filepath: str) -> bool:
    """
    Restituisce True se il file è un DICOM, controllando l'estensione,
    il Magic Number, o forzando la lettura dell'header.
    """
    p = Path(filepath)
    
    # 1. Escludi file di sistema, indici e testi
    if p.name.startswith(".") or p.name.upper() in {"DICOMDIR", "LABEL.TXT", "AUTORUN.INF"}:
        return False
    if p.suffix.lower() in {".txt", ".pdf", ".xml", ".html", ".css", ".js", ".exe", ".bat", ".sh"}:
        return False

    # 2. Controllo rapido: se ha un'estensione esplicita nota
    if p.suffix.lower() in {".dcm", ".ima", ".dicom"}:
        return True

    # 3. Controllo Magic Number standard (offset 128)
    try:
        with open(filepath, "rb") as f:
            f.seek(128)
            magic = f.read(4)
            if magic == b"DICM":
                return True
    except Exception:
        pass

    # 4. Fallback per file senza estensione e senza Magic Number (es. Mac "Eseguibile Unix")
    # Tenta di forzare la lettura dei metadati base con pydicom
    try:
        ds = pydicom.dcmread(filepath, stop_before_pixels=True, force=True)
        # Se riusciamo a leggere un attributo tipico (es. PatientName o SOPClassUID), è un DICOM
        if "PatientName" in ds or "SOPClassUID" in ds or "StudyInstanceUID" in ds:
            return True
    except Exception:
        pass
        
    return False


# ─── Logica principale ────────────────────────────────────────────────────────

def leggi_da_dicomdir(percorso_root: str) -> list:
    """
    Tenta di leggere l'indice DICOMDIR alla radice del DVD.
    Restituisce la lista dei percorsi assoluti dei file DICOM,
    oppure None se il DICOMDIR non esiste o è illeggibile.
    """
    dicomdir_path = Path(percorso_root) / "DICOMDIR"
    
    if not dicomdir_path.exists():
        dicomdir_path = Path(percorso_root) / "dicomdir"
        if not dicomdir_path.exists():
            return None

    try:
        dicom_dir = pydicom.dcmread(dicomdir_path)
        file_trovati = []
        for patient in getattr(dicom_dir, "patient_records", []):
            for study in getattr(patient, "children", []):
                for series in getattr(study, "children", []):
                    for image in getattr(series, "children", []):
                        if hasattr(image, "ReferencedFileID"):
                            ref_id = image.ReferencedFileID
                            if isinstance(ref_id, str):
                                path_relativo = ref_id
                            else:
                                path_relativo = os.path.join(*[str(x) for x in ref_id])
                            percorso_completo = os.path.join(percorso_root, path_relativo)
                            file_trovati.append(percorso_completo)
        return file_trovati if file_trovati else None
    except Exception as e:
        print(f"[WARN] Errore nella lettura del DICOMDIR: {e}")
        return None


def trova_primo_dicom(sorgente: str) -> str:
    """Cerca velocemente il primo file DICOM valido per estrarre i metadati."""
    # 1. Prova da DICOMDIR
    file_list = leggi_da_dicomdir(sorgente)
    if file_list and len(file_list) > 0:
        for f in file_list:
            if os.path.exists(f):
                return f
                
    # 2. Fallback: cerca il primo file valido
    for root_dir, _, files in os.walk(sorgente):
        for f in files:
            percorso = os.path.join(root_dir, f)
            if _e_dicom(percorso):
                return percorso
    return None


def estrai_metadati_singolo(filepath: str) -> dict:
    """Estrae i metadati da un singolo file DICOM rappresentativo."""
    ds = _leggi_primo_dcm(filepath)
    if ds is None:
        return {}

    meta = {}
    for chiave, keyword in TAG_META.items():
        if keyword is None:
            continue
        val = getattr(ds, keyword, None)
        meta[chiave] = _safe_str(val) if val is not None else ""

    meta["dimensione_matrice"] = ""
    if hasattr(ds, "Rows") and hasattr(ds, "Columns"):
        meta["dimensione_matrice"] = f"{ds.Rows}x{ds.Columns}"

    if hasattr(ds, "PixelSpacing"):
        try:
            val = ds.PixelSpacing
            meta["pixel_spacing_mm"] = f"{float(val[0]):.3f} x {float(val[1]):.3f}"
        except Exception:
            pass

    for campo_data in ("studio_data", "paziente_data_nascita", "acquisizione_data", "creazione_cd_data"):
        d = meta.get(campo_data, "")
        if len(d) == 8:
            try:
                meta[campo_data] = datetime.strptime(d, "%Y%m%d").strftime("%d/%m/%Y")
            except Exception:
                pass

    for campo_ora in ("studio_ora", "acquisizione_ora"):
        o = meta.get(campo_ora, "")
        if len(o) >= 6:
            try:
                meta[campo_ora] = datetime.strptime(o[:6], "%H%M%S").strftime("%H:%M:%S")
            except Exception:
                pass

    meta["estratto_il"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    return meta


def costruisci_nome_cartella(meta: dict) -> str:
    """Compone il nome della sottocartella paziente."""
    nome_paz = meta.get("paziente_nome", "").strip()
    if not nome_paz:
        nome_paz = "Sconosciuto Sconosciuto"

    parts = nome_paz.split()
    if len(parts) >= 2:
        nome_cartella = "_".join(parts)
    else:
        nome_cartella = nome_paz

    codice = meta.get("paziente_id", "").strip()
    if not codice:
        # Fallback se non c'è l'ID paziente
        codice = meta.get("accession_number", "").strip() or meta.get("studio_id", "").strip()
        
    if codice:
        nome_cartella += f"_{codice}"

    return _sanifica_path(nome_cartella)


def estrai_dicom_in_streaming(sorgente: str, dest_dir: Path, progress_cb=None, stop_event=None) -> int:
    """
    Raccoglie l'elenco di tutti i file nella sorgente, poi li analizza uno ad uno.
    Se sono DICOM, li copia in dest_dir forzando l'estensione .dcm. 
    Se il file non è standard (es. manca il Magic Number), lo converte in un DICOM standard.
    """
    tutti_i_file = []
    for root_dir, _, files in os.walk(sorgente):
        for f in files:
            tutti_i_file.append(os.path.join(root_dir, f))
            
    totale = len(tutti_i_file)
    dest_dir.mkdir(parents=True, exist_ok=True)
    copiati = 0
    
    for i, src in enumerate(tutti_i_file, 1):
        if stop_event and stop_event.is_set():
            break
            
        # Copia direttamente il file label.txt se presente
        if Path(src).name.lower() == "label.txt":
            shutil.copy2(src, dest_dir / Path(src).name)
            continue
            
        if _e_dicom(src):
            copiati += 1
            stem = Path(src).stem
            dest = dest_dir / f"{stem}.dcm"
            
            # Evita collisioni di nomi
            contatore = 1
            while dest.exists():
                dest = dest_dir / f"{stem}_{contatore}.dcm"
                contatore += 1
                
            # Verifica se è un DICOM standard (ha il Magic Number 'DICM')
            is_standard = False
            try:
                with open(src, "rb") as f:
                    f.seek(128)
                    if f.read(4) == b"DICM":
                        is_standard = True
            except Exception:
                pass
                
            if is_standard:
                # File già corretto, copia veloce
                shutil.copy2(src, dest)
            else:
                # File non standard (es. eseguibile Unix senza preambolo): 
                # leggiamo e risalviamo aggiungendo il preambolo standard
                try:
                    ds = pydicom.dcmread(src, force=True)
                    ds.preamble = b"\0" * 128
                    ds.save_as(dest)
                except Exception:
                    # In caso di errore anomalo, fallback alla copia semplice
                    shutil.copy2(src, dest)
            
        if progress_cb:
            progress_cb(i, totale, src, copiati)
            
    return copiati


def salva_json(meta: dict, dest_dir: Path, nome_cartella: str, totale_immagini: int):
    """Salva un file JSON con le informazioni della TAC."""
    dati = {
        "info_studio": {
            "paziente": {
                "nome":           meta.get("paziente_nome", ""),
                "id":             meta.get("paziente_id", ""),
                "data_nascita":   meta.get("paziente_data_nascita", ""),
                "sesso":          meta.get("paziente_sesso", ""),
            },
            "studio": {
                "uid":              meta.get("studio_uid", ""),
                "id":               meta.get("studio_id", ""),
                "accession_number": meta.get("accession_number", ""),
                "data":             meta.get("studio_data", ""),
                "ora":              meta.get("studio_ora", ""),
                "descrizione":      meta.get("descrizione_studio", ""),
                "modalita":         meta.get("modalita", ""),
            },
            "acquisizione": {
                "data_esecuzione":    meta.get("acquisizione_data", ""),
                "ora_esecuzione":     meta.get("acquisizione_ora", ""),
                "data_creazione_cd":  meta.get("creazione_cd_data", ""),
                "numero_immagini":    totale_immagini,
                "spessore_fetta_mm":  meta.get("spessore_fetta_mm", ""),
                "kv":                 meta.get("kv", ""),
                "mas":                meta.get("mas", ""),
                "fov_mm":             meta.get("fov_mm", ""),
                "dimensione_matrice": meta.get("dimensione_matrice", ""),
                "pixel_spacing_mm":   meta.get("pixel_spacing_mm", ""),
            },
            "scanner": {
                "produttore":  meta.get("produttore", ""),
                "modello":     meta.get("modello_scanner", ""),
                "istituzione": meta.get("istituzione", ""),
                "medico":      meta.get("medico", ""),
            },
            "estrazione": {
                "estratto_il": meta.get("estratto_il", ""),
                "cartella":    nome_cartella,
            }
        }
    }

    json_path = dest_dir / "info_tac.json"
    with open(json_path, "w", encoding="utf-8") as fp:
        json.dump(dati, fp, ensure_ascii=False, indent=4)
    return json_path


def espelli_disco(sorgente: str):
    """Espelle il disco ottico associato al percorso sorgente."""
    try:
        if os.name == "nt":  # Windows
            lettera = Path(sorgente).drive
            script = (
                f"(New-Object -ComObject Shell.Application)"
                f".NameSpace(17).ParseName('{lettera}').InvokeVerb('Eject')"
            )
            subprocess.run(["powershell", "-Command", script], check=False, timeout=10)
        else:
            import platform
            sistema = platform.system()
            if sistema == "Darwin":  # macOS
                subprocess.run(["diskutil", "eject", sorgente], check=False, timeout=10)
            else:  # Linux
                result = subprocess.run(
                    ["findmnt", "-n", "-o", "SOURCE", sorgente],
                    capture_output=True, text=True, timeout=5
                )
                device = result.stdout.strip()
                if device:
                    subprocess.run(["eject", device], check=False, timeout=10)
                else:
                    subprocess.run(["eject"], check=False, timeout=10)
    except Exception as e:
        print(f"[WARN] Impossibile espellere il disco: {e}")


# ─── GUI ──────────────────────────────────────────────────────────────────────

class AppEstrazioneDAE(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Estrazione TAC da DVD")
        self.geometry("560x520")
        self.resizable(False, False)
        self.configure(bg="#1e1e2e")

        self._sorgente = tk.StringVar()
        self._destinazione = tk.StringVar(value=str(PAZIENTI_ROOT))
        self._stop_event = threading.Event()
        self._file_trovati = []
        self._meta = {}

        self._occupato = False
        self._auto_extract_pending = False
        self._modalita_automatica = tk.BooleanVar(value=True)

        self._build_ui()
        
        self._dischi_noti = set(self._trova_dischi())
        self.after(1000, self._polling_disco)

    def _build_ui(self):
        FONT_TITLE  = ("Arial", 15, "bold")
        FONT_LABEL  = ("Arial", 10)
        FONT_BUTTON = ("Arial", 10, "bold")
        BG      = "#1e1e2e"
        FG      = "#cdd6f4"
        ACC     = "#89b4fa"
        BTN_BG  = "#313244"

        tk.Label(self, text="📀  Estrazione TAC da DVD",
                 font=FONT_TITLE, bg=BG, fg=ACC).pack(pady=(18, 6))

        # Sorgente
        frame_src = tk.LabelFrame(self, text=" Sorgente (DVD) ",
                                  bg=BG, fg=FG, font=FONT_LABEL, padx=10, pady=8)
        frame_src.pack(fill="x", padx=20, pady=6)

        tk.Entry(frame_src, textvariable=self._sorgente,
                 width=46, bg=BTN_BG, fg=FG,
                 insertbackground=FG, relief="flat").grid(row=0, column=0, padx=(0, 6))
        tk.Button(frame_src, text="Sfoglia", font=FONT_BUTTON,
                  bg=ACC, fg="#1e1e2e", relief="flat", padx=8,
                  command=self._scegli_sorgente).grid(row=0, column=1)

        tk.Button(frame_src, text="🔍 Rileva DVD automaticamente",
                  font=FONT_LABEL, bg=BTN_BG, fg=ACC, relief="flat",
                  command=self._rileva_dvd).grid(row=1, column=0, columnspan=2,
                                                  pady=(8, 0), sticky="w")

        # Destinazione
        frame_dst = tk.LabelFrame(self, text=" Destinazione (cartella pazienti) ",
                                  bg=BG, fg=FG, font=FONT_LABEL, padx=10, pady=8)
        frame_dst.pack(fill="x", padx=20, pady=6)

        tk.Entry(frame_dst, textvariable=self._destinazione,
                 width=46, bg=BTN_BG, fg=FG,
                 insertbackground=FG, relief="flat").grid(row=0, column=0, padx=(0, 6))
        tk.Button(frame_dst, text="Sfoglia", font=FONT_BUTTON,
                  bg=ACC, fg="#1e1e2e", relief="flat", padx=8,
                  command=self._scegli_dest).grid(row=0, column=1)

        # Preview
        frame_info = tk.LabelFrame(self, text=" Anteprima informazioni DVD ",
                                   bg=BG, fg=FG, font=FONT_LABEL, padx=10, pady=8)
        frame_info.pack(fill="x", padx=20, pady=6)

        self._lbl_info = tk.Label(frame_info,
                                  text="Nessun disco scansionato.",
                                  bg=BG, fg="#a6adc8", font=("Courier", 9),
                                  justify="left", anchor="w")
        self._lbl_info.pack(fill="x")

        # Automazione Checkbox
        frame_auto = tk.Frame(self, bg=BG)
        frame_auto.pack(fill="x", padx=20, pady=(2, 6))
        tk.Checkbutton(frame_auto, text="⚡ Automazione: Rileva, Scansiona ed Estrai dischi inseriti",
                       variable=self._modalita_automatica,
                       bg=BG, fg="#a6e3a1", selectcolor=BTN_BG,
                       font=FONT_LABEL, activebackground=BG, activeforeground="#a6e3a1"
                      ).pack(anchor="w")

        # Progress
        self._progress = ttk.Progressbar(self, length=520, mode="determinate")
        self._progress.pack(padx=20, pady=(6, 0))

        self._lbl_stato = tk.Label(self, text="In attesa…",
                                   bg=BG, fg="#a6adc8", font=FONT_LABEL)
        self._lbl_stato.pack(pady=(2, 6))

        # Pulsanti
        frame_btn = tk.Frame(self, bg=BG)
        frame_btn.pack(pady=8)

        self._btn_scan = tk.Button(frame_btn, text="🔍 Scansiona DVD",
                                   font=FONT_BUTTON, bg=BTN_BG, fg=FG,
                                   relief="flat", padx=12, pady=6,
                                   command=self._avvia_scansione)
        self._btn_scan.grid(row=0, column=0, padx=8)

        self._btn_estrai = tk.Button(frame_btn, text="📂 Estrai",
                                     font=FONT_BUTTON, bg="#a6e3a1", fg="#1e1e2e",
                                     relief="flat", padx=12, pady=6,
                                     state="disabled",
                                     command=self._avvia_estrazione)
        self._btn_estrai.grid(row=0, column=1, padx=8)

        self._btn_stop = tk.Button(frame_btn, text="⛔ Annulla",
                                   font=FONT_BUTTON, bg="#f38ba8", fg="#1e1e2e",
                                   relief="flat", padx=12, pady=6,
                                   state="disabled",
                                   command=self._annulla)
        self._btn_stop.grid(row=0, column=2, padx=8)

    def _scegli_sorgente(self):
        d = filedialog.askdirectory(title="Seleziona la cartella del DVD")
        if d:
            self._sorgente.set(d)

    def _scegli_dest(self):
        d = filedialog.askdirectory(title="Seleziona la cartella pazienti")
        if d:
            self._destinazione.set(d)

    def _trova_dischi(self) -> list:
        candidati = []
        if os.name == "nt":  # Windows
            import string, ctypes
            DRIVE_CDROM = 5
            for lettera in string.ascii_uppercase:
                drive = f"{lettera}:\\"
                try:
                    if ctypes.windll.kernel32.GetDriveTypeW(drive) == DRIVE_CDROM:
                        try:
                            os.listdir(drive)
                            candidati.append(drive)
                        except OSError:
                            pass
                except Exception:
                    pass
        else:
            import platform
            sistema = platform.system()
            base = "/Volumes" if sistema == "Darwin" else "/media"
            ESCLUDI_MACOS = {"Macintosh HD", "Preboot", "Recovery", "VM", "Update"}

            if os.path.isdir(base):
                for nome in os.listdir(base):
                    percorso = os.path.join(base, nome)
                    if sistema == "Darwin" and nome in ESCLUDI_MACOS:
                        continue
                    if os.path.ismount(percorso):
                        candidati.append(percorso)
        return candidati

    def _polling_disco(self):
        self.after(1000, self._polling_disco)
        
        if self._occupato or not self._modalita_automatica.get():
            if not self._occupato:
                self._dischi_noti = set(self._trova_dischi())
            return
            
        attuali = set(self._trova_dischi())
        nuovi = attuali - self._dischi_noti
        self._dischi_noti = attuali
        
        if nuovi:
            nuovo_disco = nuovi.pop()
            self._sorgente.set(nuovo_disco)
            self._lbl_stato.config(text=f"Nuovo disco rilevato: {nuovo_disco}")
            self._auto_extract_pending = True
            self._avvia_scansione()

    def _rileva_dvd(self):
        candidati = self._trova_dischi()

        if not candidati:
            messagebox.showinfo("Rilevamento DVD",
                                "Nessun disco rimovibile trovato.\n"
                                "Inserire il DVD e riprovare, oppure selezionare manualmente.")
        elif len(candidati) == 1:
            self._sorgente.set(candidati[0])
            self._lbl_stato.config(text=f"DVD rilevato: {candidati[0]}")
        else:
            top = tk.Toplevel(self)
            top.title("Seleziona disco")
            top.geometry("300x200")
            top.configure(bg="#1e1e2e")
            tk.Label(top, text="Seleziona il disco da usare:",
                     bg="#1e1e2e", fg="#cdd6f4").pack(pady=10)
            lb = tk.Listbox(top, bg="#313244", fg="#cdd6f4", selectbackground="#89b4fa")
            for c in candidati:
                lb.insert(tk.END, c)
            lb.pack(padx=10, fill="both", expand=True)
            lb.selection_set(0)

            def conferma():
                sel = lb.curselection()
                if sel:
                    self._sorgente.set(candidati[sel[0]])
                top.destroy()

            tk.Button(top, text="OK", command=conferma,
                      bg="#89b4fa", fg="#1e1e2e").pack(pady=8)
            top.grab_set()
            self.wait_window(top)

    def _aggiorna_stato(self, testo: str, colore: str = "#a6adc8"):
        self._lbl_stato.config(text=testo, fg=colore)
        self.update_idletasks()

    def _aggiorna_progress(self, indice: int, totale: int, src: str, copiati: int):
        pct = int(indice / totale * 100) if totale else 0
        self._progress["value"] = pct
        
        # Mostra sia i file ispezionati che i DICOM estratti
        self._aggiorna_stato(f"Analisi file {indice}/{totale} ({pct}%) | DICOM estratti: {copiati}")

    # ── scansione ─────────────────────────────────────────────────────────────

    def _avvia_scansione(self):
        sorgente = self._sorgente.get().strip()
        if not sorgente or not os.path.isdir(sorgente):
            messagebox.showwarning("Attenzione", "Seleziona prima una cartella sorgente valida.")
            self._auto_extract_pending = False
            return

        self._occupato = True
        self._aggiorna_stato("⏳ Ricerca file per metadati…", "#f9e2af")
        self._btn_scan.config(state="disabled")
        self._btn_estrai.config(state="disabled")

        def task():
            primo_file = trova_primo_dicom(sorgente)
            if not primo_file:
                self.after(0, self._scansione_fallita)
                return
                
            meta = estrai_metadati_singolo(primo_file)
            self.after(0, lambda: self._scansione_ok(meta))

        threading.Thread(target=task, daemon=True).start()

    def _scansione_fallita(self):
        self._occupato = False
        self._auto_extract_pending = False
        messagebox.showwarning("Nessun file DICOM",
                               "Nessun file DICOM trovato nel percorso indicato.\n"
                               "Verificare che il DVD contenga una TAC.")
        self._aggiorna_stato("❌ Nessun file trovato", "#f38ba8")
        self._btn_scan.config(state="normal")

    def _scansione_ok(self, meta: dict):
        self._meta = meta

        righe = [
            f"  Paziente   : {meta.get('paziente_nome', 'N/D')}",
            f"  ID         : {meta.get('paziente_id', 'N/D')}",
            f"  Data studio: {meta.get('studio_data', 'N/D')}",
            f"  Modalità   : {meta.get('modalita', 'N/D')}",
            f"  Descrizione: {meta.get('descrizione_studio', 'N/D')}",
            f"  Acc. Number: {meta.get('accession_number', 'N/D')}",
            f"  N. immagini: (Calcolate durante l'estrazione)",
            f"  Scanner    : {meta.get('produttore', '')} {meta.get('modello_scanner', '')}".strip(),
        ]
        self._lbl_info.config(text="\n".join(righe))
        self._aggiorna_stato(
            f"✅ Trovata TAC. Pronto per l'estrazione streaming.", "#a6e3a1"
        )
        self._btn_scan.config(state="normal")
        self._btn_estrai.config(state="normal")
        self._occupato = False

        if self._auto_extract_pending:
            self._auto_extract_pending = False
            self.after(500, self._avvia_estrazione)

    # ── estrazione ────────────────────────────────────────────────────────────

    def _avvia_estrazione(self):
        if not self._meta:
            messagebox.showwarning("Attenzione", "Esegui prima la scansione del DVD.")
            return

        dest_base = self._destinazione.get().strip()
        if not dest_base:
            messagebox.showwarning("Attenzione", "Seleziona la cartella destinazione.")
            return

        nome_cartella = costruisci_nome_cartella(self._meta)
        dest_dir = Path(dest_base) / nome_cartella

        if dest_dir.exists():
            if not self._modalita_automatica.get():
                risposta = messagebox.askyesno(
                    "Cartella esistente",
                    f"La cartella\n«{dest_dir}»\nesiste già.\n\nVerranno aggiunti o sovrascritti i file.\nProcedere?"
                )
                if not risposta:
                    return
                
        self._occupato = True
        self._stop_event.clear()
        self._btn_estrai.config(state="disabled")
        self._btn_scan.config(state="disabled")
        self._btn_stop.config(state="normal")
        self._progress["value"] = 0

        sorgente = self._sorgente.get().strip()

        def task():
            try:
                copiati = estrai_dicom_in_streaming(
                    sorgente,
                    dest_dir,
                    progress_cb=lambda idx, tot, path, estr: self.after(
                        0, lambda i=idx, t=tot, p=path, c=estr: self._aggiorna_progress(i, t, p, c)
                    ),
                    stop_event=self._stop_event,
                )

                if not self._stop_event.is_set():
                    json_path = salva_json(self._meta, dest_dir, nome_cartella, copiati)
                    self.after(0, lambda: self._estrazione_ok(dest_dir, json_path, sorgente, copiati))
                else:
                    self.after(0, self._estrazione_annullata)

            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._estrazione_errore(err))

        threading.Thread(target=task, daemon=True).start()

    def _estrazione_ok(self, dest_dir: Path, json_path: Path, sorgente: str, copiati: int):
        self._progress["value"] = 100
        self._aggiorna_stato(f"✅ Estrazione completata! (Salvate {copiati} immagini)", "#a6e3a1")
        self._btn_stop.config(state="disabled")
        self._btn_scan.config(state="normal")

        espelli_disco(sorgente)

        if not self._modalita_automatica.get():
            messagebox.showinfo("Completato",
                                f"Estrazione completata con successo!\n\n"
                                f"Salvate {copiati} immagini DICOM.\n\n"
                                f"Cartella: {dest_dir}\n"
                                f"JSON info: {json_path.name}\n\n"
                                f"Espello il disco…")

        self._aggiorna_stato("💿 Disco espulso. In attesa del prossimo...", "#89b4fa")
        self._sorgente.set("")
        self._lbl_info.config(text="Nessun disco scansionato.")
        self._meta = {}
        self._occupato = False

    def _estrazione_errore(self, errore: str):
        self._aggiorna_stato(f"❌ Errore: {errore}", "#f38ba8")
        if not self._modalita_automatica.get():
            messagebox.showerror("Errore durante l'estrazione", errore)
        self._btn_stop.config(state="disabled")
        self._btn_scan.config(state="normal")
        self._btn_estrai.config(state="normal")
        self._occupato = False

    def _estrazione_annullata(self):
        self._aggiorna_stato("⛔ Operazione annullata.", "#f38ba8")
        self._btn_stop.config(state="disabled")
        self._btn_scan.config(state="normal")
        self._btn_estrai.config(state="normal")
        self._occupato = False

    def _annulla(self):
        self._stop_event.set()


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = AppEstrazioneDAE()
    app.mainloop()

