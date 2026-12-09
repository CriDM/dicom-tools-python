#!/usr/bin/env python3
"""
py/anonimizzatore.py
────────────────────
Anonimizzatore DICOM portatile per serie (CLI + GUI Tkinter).

Caratteristiche principali:
- Dipendenze minimali: solo libreria standard Python + pydicom
  (tkinter viene importato solo in modalità GUI).
- Raggruppamento per (StudyInstanceUID, SeriesInstanceUID) e ordinamento fisico
  delle slice: nessuna sovrascrittura né mescolamento tra serie.
- Filtro opzionale (--only-ct): di default include tutte le serie; con
  --only-ct esclude serie non-CT, Secondary Capture, Dose Report e
  immagini con BurnedInAnnotation == "YES".
- Anonimizzazione reale: sovrascrive PatientName/PatientID, svuota i tag PHI,
  rimappa coerentemente Study/Series/FrameOfReference/SOP Instance UID e
  rimuove tutti i tag privati (ds.remove_private_tags()).
- Doppia tracciabilità:
  1) registro_associazioni_PRIVATO.csv (FUORI dalla cartella output) con la
     mappatura completa inclusi i motivi di esclusione delle serie scartate.
  2) series_inventory_ANON.csv (DENTRO la cartella output) privo di PHI, con
     i soli ID anonimi e metadati tecnici per la selezione della coorte.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import statistics
import sys
import threading
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import pydicom
from pydicom.uid import generate_uid


# ─── Colonne CSV ──────────────────────────────────────────────────────────────

REGISTRO_PRIVATO_FIELDS = [
    "ID_Anonimo",
    "cartella_sorgente",
    "paziente_nome",
    "paziente_id",
    "paziente_data_nascita",
    "paziente_sesso",
    "studio_data",
    "studio_descrizione",
    "studio_uid_originale",
    "studio_uid_anonimo",
    "serie_uid_originale",
    "serie_uid_anonimo",
    "serie_numero",
    "serie_descrizione",
    "serie_cartella_anonima",
    "modalita",
    "n_file_sorgente",
    "n_file_copiati",
    "stato",
    "motivo_esclusione",
    "scanner_produttore",
    "scanner_modello",
    "scanner_istituzione",
    "data_anonimizzazione",
]

INVENTORY_ANON_FIELDS = [
    "patient_anon_id",
    "series_folder",
    "relative_path",
    "study_uid_anon",
    "series_uid_anon",
    "modality",
    "series_number",
    "series_description",
    "n_slices",
    "rows",
    "cols",
    "slice_thickness_mm",
    "z_spacing_mm",
    "pixel_spacing_mm",
    "kvp",
    "contrast_bolus_agent",
    "convolution_kernel",
    "manufacturer",
    "manufacturer_model",
]

PHI_TAGS_TO_BLANK = [
    "PatientBirthDate",
    "PatientSex",
    "PatientAge",
    "PatientWeight",
    "PatientSize",
    "PatientAddress",
    "PatientTelephoneNumbers",
    "OtherPatientIDs",
    "OtherPatientNames",
    "PatientComments",
    "InstitutionName",
    "InstitutionAddress",
    "InstitutionalDepartmentName",
    "StationName",
    "DeviceSerialNumber",
    "ReferringPhysicianName",
    "PerformingPhysicianName",
    "OperatorsName",
    "NameOfPhysiciansReadingStudy",
    "PhysiciansOfRecord",
    "RequestingPhysician",
    "StudyID",
    "AccessionNumber",
    "StudyDate",
    "StudyTime",
    "SeriesDate",
    "SeriesTime",
    "AcquisitionDate",
    "AcquisitionTime",
    "ContentDate",
    "ContentTime",
    "InstanceCreationDate",
    "InstanceCreationTime",
    "StudyComments",
    "ImageComments",
]

SECONDARY_CAPTURE_SOP_PREFIX = "1.2.840.10008.5.1.4.1.1.7"
RADIATION_DOSE_SR_SOP_PREFIX = "1.2.840.10008.5.1.4.1.1.88.67"


# ─── Utility ──────────────────────────────────────────────────────────────────

def _safe_str(val) -> str:
    """Normalizza un valore DICOM rimuovendo '^' e spazi superflui."""
    if val is None:
        return ""
    return str(val).replace("^", " ").strip()


def _sanitize_name(text: str, max_len: int = 40) -> str:
    """Sanitizza una descrizione serie per l'uso come nome cartella."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip())
    cleaned = cleaned.strip("._-")
    if not cleaned:
        return "UNKNOWN"
    return cleaned[:max_len]


def _is_dicom_file(path: Path) -> bool:
    """Verifica se il file è un DICOM (estensione .dcm/.ima o header DICM)."""
    if not path.is_file():
        return False
    suffix = path.suffix.lower()
    if suffix in {".dcm", ".ima"}:
        return True
    if suffix == "":
        try:
            with open(path, "rb") as f:
                f.seek(128)
                return f.read(4) == b"DICM"
        except OSError:
            return False
    return False


def validate_registro_outside_output(registro_path: Path, output_dir: Path) -> None:
    """Impedisce che il registro privato venga salvato dentro la cartella anonimizzata."""
    reg_resolved = registro_path.resolve()
    out_resolved = output_dir.resolve()
    try:
        is_inside = reg_resolved.is_relative_to(out_resolved)
    except AttributeError:
        is_inside = os.path.commonpath([str(reg_resolved), str(out_resolved)]) == str(out_resolved)
    if is_inside:
        raise ValueError(
            f"SICUREZZA PRIVACY: il file registro privato ({reg_resolved}) NON può trovarsi "
            f"dentro la cartella di output anonimizzata ({out_resolved})."
        )


def _compute_z_pos(ds: pydicom.Dataset) -> Optional[float]:
    """Proietta ImagePositionPatient sulla normale definita da ImageOrientationPatient."""
    ipp = getattr(ds, "ImagePositionPatient", None)
    iop = getattr(ds, "ImageOrientationPatient", None)
    if ipp is None or len(ipp) < 3:
        return None
    try:
        px, py, pz = float(ipp[0]), float(ipp[1]), float(ipp[2])
        if iop is not None and len(iop) >= 6:
            rx, ry, rz = float(iop[0]), float(iop[1]), float(iop[2])
            cx, cy, cz = float(iop[3]), float(iop[4]), float(iop[5])
            nx = ry * cz - rz * cy
            ny = rz * cx - rx * cz
            nz = rx * cy - ry * cx
            return px * nx + py * ny + pz * nz
        return pz
    except (TypeError, ValueError):
        return None


def _sort_series_entries(entries: list[tuple[Path, pydicom.Dataset]]) -> tuple[list[tuple[Path, pydicom.Dataset]], list[float]]:
    """Ordina le slice fisicamente lungo la normale, con fallback su InstanceNumber e nome file."""
    with_z = []
    for path, ds in entries:
        z_pos = _compute_z_pos(ds)
        try:
            inst = int(getattr(ds, "InstanceNumber", 0))
        except (TypeError, ValueError):
            inst = 0
        with_z.append((z_pos, inst, path.name, path, ds))

    all_have_z = all(item[0] is not None for item in with_z)
    if all_have_z:
        with_z.sort(key=lambda item: (item[0], item[1], item[2]))
        z_positions = [item[0] for item in with_z]  # type: ignore[misc]
    else:
        with_z.sort(key=lambda item: (item[1], item[2]))
        z_positions = []

    return [(item[3], item[4]) for item in with_z], z_positions


def _check_series_exclusion(ds: pydicom.Dataset, include_non_ct: bool) -> Optional[str]:
    """Restituisce il motivo di esclusione della serie, oppure None se inclusa."""
    if include_non_ct:
        return None

    reasons = []
    modality = _safe_str(getattr(ds, "Modality", "")).upper()
    if modality != "CT":
        reasons.append(f"Modality={modality or 'MISSING'} != CT")

    sop_class = _safe_str(getattr(ds, "SOPClassUID", ""))
    if sop_class.startswith(SECONDARY_CAPTURE_SOP_PREFIX):
        reasons.append("Secondary Capture SOPClassUID")
    elif sop_class.startswith(RADIATION_DOSE_SR_SOP_PREFIX):
        reasons.append("Radiation Dose SR SOPClassUID")

    burned = _safe_str(getattr(ds, "BurnedInAnnotation", "")).upper()
    if burned == "YES":
        reasons.append("BurnedInAnnotation=YES")

    image_type = getattr(ds, "ImageType", None)
    if image_type is not None:
        it_str = " ".join(str(x).upper() for x in image_type) if isinstance(image_type, (list, tuple, pydicom.multival.MultiValue)) else str(image_type).upper()
        if "SECONDARY" in it_str or "SCREEN SAVE" in it_str:
            reasons.append(f"ImageType={it_str}")

    return "; ".join(reasons) if reasons else None


def _append_csv_rows(csv_path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    """Appende righe a un CSV esistente senza duplicare l'intestazione."""
    if not rows:
        return
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    file_exists = csv_path.exists() and csv_path.stat().st_size > 0
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def _anonymize_dataset(
    ds: pydicom.Dataset,
    id_anonimo: str,
    new_study_uid: str,
    new_series_uid: str,
    frame_uid_map: dict[str, str],
) -> None:
    """Applica anonimizzazione completa in-place su un pydicom.Dataset."""
    ds.PatientName = id_anonimo
    ds.PatientID = id_anonimo

    for tag in PHI_TAGS_TO_BLANK:
        if tag in ds:
            try:
                ds.data_element(tag).value = ""
            except Exception:
                del ds[tag]

    ds.StudyInstanceUID = new_study_uid
    ds.SeriesInstanceUID = new_series_uid

    orig_for = _safe_str(getattr(ds, "FrameOfReferenceUID", ""))
    if orig_for:
        if orig_for not in frame_uid_map:
            frame_uid_map[orig_for] = generate_uid()
        ds.FrameOfReferenceUID = frame_uid_map[orig_for]

    new_sop_uid = generate_uid()
    ds.SOPInstanceUID = new_sop_uid
    if hasattr(ds, "file_meta") and ds.file_meta is not None:
        ds.file_meta.MediaStorageSOPInstanceUID = new_sop_uid

    ds.remove_private_tags()


# ─── Core Pipeline ────────────────────────────────────────────────────────────

def anonimizza_cartella(
    cartella_sorgente: Path | str,
    cartella_destinazione_base: Path | str,
    file_registro_csv: Path | str,
    callback_log: Callable[[str], None] = print,
    include_non_ct: bool = True,
    inventory_csv: Optional[Path | str] = None,
) -> tuple[bool, int, int]:
    """
    Scansiona ricorsivamente la cartella sorgente di un paziente, raggruppa per
    (StudyInstanceUID, SeriesInstanceUID), anonimizza le serie valide e salva
    tracciabilità privata e inventario tecnico anonimo.

    Returns:
        (successo, n_serie_copiate, n_serie_escluse)
    """
    src_dir = Path(cartella_sorgente)
    out_base = Path(cartella_destinazione_base)
    reg_csv = Path(file_registro_csv)
    inv_csv = Path(inventory_csv) if inventory_csv else (out_base / "series_inventory_ANON.csv")

    validate_registro_outside_output(reg_csv, out_base)

    # 1. Scoperta ricorsiva e raggruppamento per (StudyInstanceUID, SeriesInstanceUID)
    groups: dict[tuple[str, str], list[tuple[Path, pydicom.Dataset]]] = defaultdict(list)
    total_files = 0

    for root, _, files in os.walk(src_dir):
        for fname in sorted(files):
            fpath = Path(root) / fname
            if not _is_dicom_file(fpath):
                continue
            total_files += 1
            try:
                ds_hdr = pydicom.dcmread(str(fpath), stop_before_pixels=True, force=True)
                study_uid = _safe_str(getattr(ds_hdr, "StudyInstanceUID", "")) or "NO_STUDY_UID"
                series_uid = _safe_str(getattr(ds_hdr, "SeriesInstanceUID", "")) or f"NO_SERIES_{fpath.parent.name}"
                groups[(study_uid, series_uid)].append((fpath, ds_hdr))
            except Exception as exc:
                callback_log(f"  [WARN] Lettura header fallita per {fpath.name}: {exc}")

    if not groups:
        callback_log(f"  [SKIP] Nessun file DICOM valido trovato ({total_files} candidati).")
        return False, 0, 0

    id_anonimo = f"ANON_{uuid.uuid4().hex[:8].upper()}"
    timestamp = datetime.now().isoformat(timespec="seconds")

    study_uid_map: dict[str, str] = {}
    frame_uid_map: dict[str, str] = {}
    registro_rows: list[dict] = []
    inventory_rows: list[dict] = []

    # Ordina i gruppi per SeriesNumber per numerazione deterministica S001, S002...
    def _group_sort_key(item):
        (_, _), entries = item
        ds0 = entries[0][1]
        try:
            snum = int(getattr(ds0, "SeriesNumber", 999999))
        except (TypeError, ValueError):
            snum = 999999
        return (snum, _safe_str(getattr(ds0, "SeriesDescription", "")), item[0][1])

    sorted_groups = sorted(groups.items(), key=_group_sort_key)

    series_counter = 0
    excluded_counter = 0
    patient_out_dir = out_base / id_anonimo

    for (orig_study_uid, orig_series_uid), entries in sorted_groups:
        ds0 = entries[0][1]
        exclusion_reason = _check_series_exclusion(ds0, include_non_ct=include_non_ct)

        paz_nome = _safe_str(getattr(ds0, "PatientName", ""))
        paz_id = _safe_str(getattr(ds0, "PatientID", ""))
        paz_dob = _safe_str(getattr(ds0, "PatientBirthDate", ""))
        paz_sex = _safe_str(getattr(ds0, "PatientSex", ""))
        studio_data = _safe_str(getattr(ds0, "StudyDate", ""))
        studio_desc = _safe_str(getattr(ds0, "StudyDescription", ""))
        serie_num = _safe_str(getattr(ds0, "SeriesNumber", ""))
        serie_desc = _safe_str(getattr(ds0, "SeriesDescription", ""))
        modalita = _safe_str(getattr(ds0, "Modality", ""))
        produttore = _safe_str(getattr(ds0, "Manufacturer", ""))
        modello = _safe_str(getattr(ds0, "ManufacturerModelName", ""))
        istituzione = _safe_str(getattr(ds0, "InstitutionName", ""))

        if exclusion_reason is not None:
            excluded_counter += 1
            registro_rows.append({
                "ID_Anonimo": id_anonimo,
                "cartella_sorgente": str(src_dir),
                "paziente_nome": paz_nome,
                "paziente_id": paz_id,
                "paziente_data_nascita": paz_dob,
                "paziente_sesso": paz_sex,
                "studio_data": studio_data,
                "studio_descrizione": studio_desc,
                "studio_uid_originale": orig_study_uid,
                "studio_uid_anonimo": "",
                "serie_uid_originale": orig_series_uid,
                "serie_uid_anonimo": "",
                "serie_numero": serie_num,
                "serie_descrizione": serie_desc,
                "serie_cartella_anonima": "",
                "modalita": modalita,
                "n_file_sorgente": len(entries),
                "n_file_copiati": 0,
                "stato": "ESCLUSA",
                "motivo_esclusione": exclusion_reason,
                "scanner_produttore": produttore,
                "scanner_modello": modello,
                "scanner_istituzione": istituzione,
                "data_anonimizzazione": timestamp,
            })
            continue

        series_counter += 1
        if orig_study_uid not in study_uid_map:
            study_uid_map[orig_study_uid] = generate_uid()
        new_study_uid = study_uid_map[orig_study_uid]
        new_series_uid = generate_uid()

        desc_tag = _sanitize_name(serie_desc or modalita or "SERIES")
        series_folder_name = f"S{series_counter:03d}_{desc_tag}"
        series_out_dir = patient_out_dir / series_folder_name
        series_out_dir.mkdir(parents=True, exist_ok=True)

        sorted_entries, z_positions = _sort_series_entries(entries)
        copied_count = 0

        for slice_idx, (fpath, _) in enumerate(sorted_entries, start=1):
            try:
                ds = pydicom.dcmread(str(fpath), force=True)
                _anonymize_dataset(
                    ds=ds,
                    id_anonimo=id_anonimo,
                    new_study_uid=new_study_uid,
                    new_series_uid=new_series_uid,
                    frame_uid_map=frame_uid_map,
                )
                dest_file = series_out_dir / f"IM_{slice_idx:04d}.dcm"
                ds.save_as(str(dest_file))
                copied_count += 1
            except Exception as exc:
                callback_log(f"  [WARN] Errore copia {fpath.name}: {exc}")

        z_spacing_mm = ""
        if len(z_positions) >= 2:
            diffs = [abs(z_positions[i + 1] - z_positions[i]) for i in range(len(z_positions) - 1)]
            pos_diffs = [d for d in diffs if d > 1e-4]
            if pos_diffs:
                z_spacing_mm = f"{statistics.median(pos_diffs):.4f}"

        px_sp = getattr(ds0, "PixelSpacing", None)
        px_sp_str = ""
        if px_sp is not None and len(px_sp) >= 2:
            try:
                px_sp_str = f"{float(px_sp[0]):.4f}x{float(px_sp[1]):.4f}"
            except (TypeError, ValueError):
                px_sp_str = _safe_str(px_sp)

        conv_kernel = getattr(ds0, "ConvolutionKernel", "")
        if isinstance(conv_kernel, (list, tuple, pydicom.multival.MultiValue)):
            conv_kernel_str = "/".join(_safe_str(x) for x in conv_kernel)
        else:
            conv_kernel_str = _safe_str(conv_kernel)

        rel_path = f"{id_anonimo}/{series_folder_name}"

        registro_rows.append({
            "ID_Anonimo": id_anonimo,
            "cartella_sorgente": str(src_dir),
            "paziente_nome": paz_nome,
            "paziente_id": paz_id,
            "paziente_data_nascita": paz_dob,
            "paziente_sesso": paz_sex,
            "studio_data": studio_data,
            "studio_descrizione": studio_desc,
            "studio_uid_originale": orig_study_uid,
            "studio_uid_anonimo": new_study_uid,
            "serie_uid_originale": orig_series_uid,
            "serie_uid_anonimo": new_series_uid,
            "serie_numero": serie_num,
            "serie_descrizione": serie_desc,
            "serie_cartella_anonima": rel_path,
            "modalita": modalita,
            "n_file_sorgente": len(entries),
            "n_file_copiati": copied_count,
            "stato": "COPIATA",
            "motivo_esclusione": "",
            "scanner_produttore": produttore,
            "scanner_modello": modello,
            "scanner_istituzione": istituzione,
            "data_anonimizzazione": timestamp,
        })

        inventory_rows.append({
            "patient_anon_id": id_anonimo,
            "series_folder": series_folder_name,
            "relative_path": rel_path,
            "study_uid_anon": new_study_uid,
            "series_uid_anon": new_series_uid,
            "modality": modalita,
            "series_number": serie_num,
            "series_description": serie_desc,
            "n_slices": copied_count,
            "rows": _safe_str(getattr(ds0, "Rows", "")),
            "cols": _safe_str(getattr(ds0, "Columns", "")),
            "slice_thickness_mm": _safe_str(getattr(ds0, "SliceThickness", "")),
            "z_spacing_mm": z_spacing_mm,
            "pixel_spacing_mm": px_sp_str,
            "kvp": _safe_str(getattr(ds0, "KVP", "")),
            "contrast_bolus_agent": _safe_str(getattr(ds0, "ContrastBolusAgent", "")),
            "convolution_kernel": conv_kernel_str,
            "manufacturer": produttore,
            "manufacturer_model": modello,
        })

    _append_csv_rows(reg_csv, REGISTRO_PRIVATO_FIELDS, registro_rows)
    _append_csv_rows(inv_csv, INVENTORY_ANON_FIELDS, inventory_rows)

    callback_log(
        f"  [OK] -> {id_anonimo}: {series_counter} serie copiate, "
        f"{excluded_counter} escluse."
    )
    return True, series_counter, excluded_counter


def run_batch_cli(
    input_dir: Path,
    output_dir: Path,
    registro_csv: Path,
    include_non_ct: bool = True,
) -> int:
    """Esecuzione batch da terminale (senza dipendenza da Tkinter)."""
    if not input_dir.is_dir():
        print(f"Errore: cartella input non trovata: {input_dir}", file=sys.stderr)
        return 1

    validate_registro_outside_output(registro_csv, output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    patient_dirs = sorted(
        d for d in input_dir.iterdir()
        if d.is_dir() and not d.name.startswith(".")
    )
    if not patient_dirs:
        print(f"Errore: nessuna sottocartella paziente trovata in {input_dir}", file=sys.stderr)
        return 1

    print(f"Avvio anonimizzazione di {len(patient_dirs)} cartelle paziente...")
    total_copied_series = 0
    total_excluded_series = 0
    processed_patients = 0

    for idx, pdir in enumerate(patient_dirs, start=1):
        print(f"[{idx}/{len(patient_dirs)}] Elaborazione cartella paziente...")
        ok, n_cop, n_exc = anonimizza_cartella(
            cartella_sorgente=pdir,
            cartella_destinazione_base=output_dir,
            file_registro_csv=registro_csv,
            callback_log=print,
            include_non_ct=include_non_ct,
        )
        if ok:
            processed_patients += 1
            total_copied_series += n_cop
            total_excluded_series += n_exc

    print(
        f"\nCompletato: {processed_patients}/{len(patient_dirs)} pazienti | "
        f"{total_copied_series} serie copiate | {total_excluded_series} serie escluse."
    )
    print(f"Output anonimo: {output_dir.resolve()}")
    print(f"Inventario tecnico: {(output_dir / 'series_inventory_ANON.csv').resolve()}")
    print(f"Registro privato (fuori output): {registro_csv.resolve()}")
    return 0


# ─── Interfaccia Grafica (import lazy di tkinter) ─────────────────────────────

def launch_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class AppAnonimizzatore(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("Anonimizzatore DICOM per Serie")
            self.geometry("640x580")
            self.resizable(False, False)
            self.configure(bg="#1e1e2e")

            self._cartella_input = tk.StringVar()
            self._cartella_output = tk.StringVar()
            self._file_csv = tk.StringVar(value=str(Path.cwd() / "registro_associazioni_PRIVATO.csv"))
            self._include_non_ct = tk.BooleanVar(value=True)

            self._build_ui()

        def _build_ui(self):
            bg = "#1e1e2e"
            fg = "#cdd6f4"
            acc = "#89b4fa"
            btn_bg = "#313244"

            tk.Label(
                self,
                text="Anonimizzazione DICOM per Serie",
                font=("Arial", 16, "bold"),
                bg=bg,
                fg=acc,
            ).pack(pady=14)

            frame_in = tk.LabelFrame(self, text=" Cartella Radice Pazienti (Sorgente) ", bg=bg, fg=fg, padx=10, pady=8)
            frame_in.pack(fill="x", padx=20, pady=5)
            tk.Entry(frame_in, textvariable=self._cartella_input, width=52, bg=btn_bg, fg=fg).grid(row=0, column=0, padx=5)
            tk.Button(frame_in, text="Sfoglia", bg=acc, command=self._scegli_input).grid(row=0, column=1)

            frame_out = tk.LabelFrame(self, text=" Cartella Destinazione (Anonimizzata) ", bg=bg, fg=fg, padx=10, pady=8)
            frame_out.pack(fill="x", padx=20, pady=5)
            tk.Entry(frame_out, textvariable=self._cartella_output, width=52, bg=btn_bg, fg=fg).grid(row=0, column=0, padx=5)
            tk.Button(frame_out, text="Sfoglia", bg=acc, command=self._scegli_output).grid(row=0, column=1)

            frame_csv = tk.LabelFrame(self, text=" CSV Registro Privato (DEVE stare fuori dall'output) ", bg=bg, fg=fg, padx=10, pady=8)
            frame_csv.pack(fill="x", padx=20, pady=5)
            tk.Entry(frame_csv, textvariable=self._file_csv, width=52, bg=btn_bg, fg=fg).grid(row=0, column=0, padx=5)
            tk.Button(frame_csv, text="Sfoglia", bg=acc, command=self._scegli_csv).grid(row=0, column=1)

            tk.Checkbutton(
                self,
                text="Includi anche serie non-CT / Secondary Capture",
                variable=self._include_non_ct,
                bg=bg,
                fg=fg,
                selectcolor=btn_bg,
                activebackground=bg,
                activeforeground=fg,
            ).pack(anchor="w", padx=22, pady=4)

            self.text_log = tk.Text(self, height=9, width=70, bg=btn_bg, fg="#a6e3a1", font=("Courier", 9))
            self.text_log.pack(padx=20, pady=8)

            self.progress = ttk.Progressbar(self, length=590, mode="determinate")
            self.progress.pack(padx=20, pady=5)

            self.btn_avvia = tk.Button(
                self,
                text="Avvia Anonimizzazione",
                font=("Arial", 12, "bold"),
                bg="#a6e3a1",
                fg="#1e1e2e",
                command=self._avvia_processo,
            )
            self.btn_avvia.pack(pady=10)

        def _scegli_input(self):
            d = filedialog.askdirectory(title="Seleziona la cartella radice")
            if d:
                self._cartella_input.set(d)

        def _scegli_output(self):
            d = filedialog.askdirectory(title="Seleziona la cartella di destinazione")
            if d:
                self._cartella_output.set(d)
                out_p = Path(d)
                self._file_csv.set(str(out_p.parent / "registro_associazioni_PRIVATO.csv"))

        def _scegli_csv(self):
            f = filedialog.asksaveasfilename(title="Salva CSV Privato", defaultextension=".csv", filetypes=[("CSV", "*.csv")])
            if f:
                self._file_csv.set(f)

        def _log(self, messaggio: str):
            self.text_log.insert(tk.END, messaggio + "\n")
            self.text_log.see(tk.END)

        def _avvia_processo(self):
            in_dir = self._cartella_input.get().strip()
            out_dir = self._cartella_output.get().strip()
            csv_file = self._file_csv.get().strip()

            if not os.path.isdir(in_dir) or not out_dir or not csv_file:
                messagebox.showwarning("Attenzione", "Compila tutti i campi.")
                return

            try:
                validate_registro_outside_output(Path(csv_file), Path(out_dir))
            except ValueError as err:
                messagebox.showerror("Errore sicurezza privacy", str(err))
                return

            self.btn_avvia.config(state=tk.DISABLED)
            self.text_log.delete(1.0, tk.END)
            self.progress["value"] = 0

            threading.Thread(
                target=self._esegui_batch,
                args=(in_dir, out_dir, csv_file, self._include_non_ct.get()),
                daemon=True,
            ).start()

        def _esegui_batch(self, radice_input: str, cartella_output: str, file_csv: str, include_non_ct: bool):
            radice = Path(radice_input)
            sottocartelle = sorted(d for d in radice.iterdir() if d.is_dir() and not d.name.startswith("."))
            totale = len(sottocartelle)

            if totale == 0:
                self.after(0, lambda: self._log("Nessuna cartella paziente trovata."))
                self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))
                return

            self.after(0, lambda: self._log(f"Trovate {totale} cartelle da elaborare..."))

            for i, cartella_paz in enumerate(sottocartelle, 1):
                self.after(0, lambda val=int((i / totale) * 100): self.progress.config(value=val))
                anonimizza_cartella(
                    cartella_sorgente=cartella_paz,
                    cartella_destinazione_base=cartella_output,
                    file_registro_csv=file_csv,
                    callback_log=lambda msg: self.after(0, lambda m=msg: self._log(m)),
                    include_non_ct=include_non_ct,
                )

            self.after(0, lambda: self._log("\nProcesso completato!"))
            self.after(0, lambda: messagebox.showinfo("Completato", "Anonimizzazione terminata."))
            self.after(0, lambda: self.btn_avvia.config(state=tk.NORMAL))

    app = AppAnonimizzatore()
    app.mainloop()


# ─── Entry Point ──────────────────────────────────────────────────────────────

def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Anonimizzatore DICOM per serie (eseguire senza argomenti per avviare la GUI)."
    )
    parser.add_argument("--input", type=str, default=None, help="Cartella radice con le sottocartelle paziente")
    parser.add_argument("--output", type=str, default=None, help="Cartella destinazione anonimizzata")
    parser.add_argument(
        "--registro",
        type=str,
        default=None,
        help="Percorso CSV registro privato (default: <output_parent>/registro_associazioni_PRIVATO.csv)",
    )
    parser.add_argument(
        "--include-non-ct",
        action="store_true",
        help="Includi tutte le serie incluse non-CT / Secondary Capture (attivo di default)",
    )
    parser.add_argument(
        "--only-ct",
        action="store_true",
        help="Escludi serie non-CT, Secondary Capture, Dose Report e BurnedInAnnotation=YES",
    )
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    if args.input is None and args.output is None:
        launch_gui()
        return 0

    if not args.input or not args.output:
        print("Errore: in modalità CLI è necessario specificare sia --input che --output.", file=sys.stderr)
        return 1

    output_dir = Path(args.output)
    registro_csv = Path(args.registro) if args.registro else (output_dir.resolve().parent / "registro_associazioni_PRIVATO.csv")

    try:
        return run_batch_cli(
            input_dir=Path(args.input),
            output_dir=output_dir,
            registro_csv=registro_csv,
            include_non_ct=not args.only_ct,
        )
    except ValueError as err:
        print(f"Errore: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
