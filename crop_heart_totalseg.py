#!/usr/bin/env python3
"""
crop_heart_totalseg.py
──────────────────────
Ritaglia automaticamente un cubo 3D centrato sul cuore da una TC toracica (NIfTI o DICOM)
utilizzando TotalSegmentator per identificare la maschera anatomica del cuore.

Funzionalità:
1. Segmentazione rapida del cuore tramite TotalSegmentator (fast mode).
2. Calcolo del bounding box 3D con margine configurabile (in voxel o in mm).
3. Ritaglio a piena risoluzione spaziale del volume originale.
4. Aggiornamento esatto della matrice affine (coordinate fisiche / orientamento preservati).
5. Salvataggio del cubo ritagliato (.nii.gz), opzionalmente della maschera e dei metadati JSON.
6. Supporto per visualizzazione immediata tramite viewer integrato.

Uso da linea di comando:
    python crop_heart_totalseg.py -i scansione.nii.gz -o cuore_croppato.nii.gz --margin 10 --view
"""

import os
import sys
import json
import argparse
import logging
from pathlib import Path
from typing import Optional, Tuple, Dict, Any, List

import numpy as np
import nibabel as nib

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("HeartCropper")


def convert_dicom_to_nifti_if_needed(input_path: str | Path) -> Tuple[nib.Nifti1Image, bool, Optional[Path]]:
    """
    Se l'input è una cartella DICOM, la converte temporaneamente in NIfTI tramite SimpleITK.
    Altrimenti carica direttamente il file NIfTI via nibabel.

    Returns:
        (nib.Nifti1Image, is_temp, temp_path)
    """
    p = Path(input_path)
    if p.is_dir():
        logger.info(f"Rilevata cartella DICOM: {p}")
        try:
            import SimpleITK as sitk
        except ImportError:
            raise ImportError(
                "Per caricare direttamente una cartella DICOM è richiesto SimpleITK.\n"
                "Installa con: pip install SimpleITK"
            )

        reader = sitk.ImageSeriesReader()
        dicom_files = reader.GetGDCMSeriesFileNames(str(p))
        if not dicom_files:
            raise ValueError(f"Nessun file DICOM trovato nella cartella: {p}")

        reader.SetFileNames(dicom_files)
        sitk_img = reader.Execute()

        import tempfile
        tmp_file = Path(tempfile.gettempdir()) / f"temp_converted_{os.getpid()}.nii.gz"
        sitk.WriteImage(sitk_img, str(tmp_file))
        logger.info(f"Convertito temporaneamente in NIfTI: {tmp_file}")
        
        nii_img = nib.load(str(tmp_file))
        return nii_img, True, tmp_file

    elif p.is_file():
        if not (p.name.endswith(".nii") or p.name.endswith(".nii.gz")):
            raise ValueError(f"Formato non supportato: {p.name}. Atteso .nii o .nii.gz")
        nii_img = nib.load(str(p))
        return nii_img, False, None
    else:
        raise FileNotFoundError(f"Percorso non trovato: {input_path}")


def resolve_device(device: str = "auto") -> str:
    """
    Rileva automaticamente la migliore risorsa di calcolo:
    - 'gpu' se CUDA è disponibile
    - 'mps' se Apple Silicon Metal è disponibile
    - 'cpu' come fallback
    """
    if device == "auto":
        try:
            import torch
            if torch.cuda.is_available():
                return "gpu"
            elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                return "mps"
            else:
                return "cpu"
        except Exception:
            return "cpu"
    return device


def run_totalsegmentator_heart(
    ct_img: nib.Nifti1Image,
    fast: bool = True,
    device: str = "auto",
    quiet: bool = True
) -> np.ndarray:
    """
    Esegue TotalSegmentator per estrarre la maschera cardiaca.
    Gestisce in modo compatibile sia TotalSegmentator v1 (label 'heart')
    che TotalSegmentator v2 (suddivisione in camere / task 'total' o 'heart').

    Returns:
        mask_data (np.ndarray): Maschera booleana 3D (stessa shape di ct_img)
    """
    device = resolve_device(device)
    logger.info(f"Dispositivo di calcolo selezionato: {device.upper()}")

    try:
        from totalsegmentator.python_api import totalsegmentator
    except ImportError:
        raise ImportError(
            "\n" + "=" * 70 + "\n"
            "TotalSegmentator non è installato nell'ambiente Python attivo!\n"
            "Per installarlo esegui:\n"
            "    pip install TotalSegmentator\n"
            "=" * 70 + "\n"
        )

    # In TotalSegmentator v2 il cuore è diviso nelle 5 strutture cardiache principali,
    # mentre in v1 esisteva la singola ROI 'heart'.
    # Proviamo prima con 'heart'; in caso di errore di validazione riproviamo con le sotto-strutture.
    candidate_subsets = [
        ["heart"],
        ["heart_myocardium", "heart_atrium_left", "heart_atrium_right", "heart_ventricle_left", "heart_ventricle_right"]
    ]

    mask_img_or_dict = None
    last_err = None

    for roi_subset in candidate_subsets:
        try:
            logger.info(f"Esecuzione TotalSegmentator (task='total', roi_subset={roi_subset}, fast={fast}, device={device})...")
            mask_img_or_dict = totalsegmentator(
                input=ct_img,
                task="total",
                roi_subset=roi_subset,
                fast=fast,
                device=device,
                quiet=quiet
            )
            break
        except Exception as e:
            last_err = e
            logger.warning(f"Tentativo con roi_subset={roi_subset} fallito: {e}. Tento con subset alternativo...")

    # Se entrambi i tentativi su task='total' falliscono, tentiamo con task='heart'
    if mask_img_or_dict is None:
        try:
            logger.info("Tentativo alternativo con task='heart'...")
            mask_img_or_dict = totalsegmentator(
                input=ct_img,
                task="heart",
                fast=fast,
                device=device,
                quiet=quiet
            )
        except Exception as e:
            raise RuntimeError(
                f"Impossibile eseguire TotalSegmentator. Errore finale: {e}\n"
                f"Errore precedente: {last_err}"
            )

    # TotalSegmentator può restituire:
    # 1. Un oggetto nibabel.Nifti1Image (se multilabel=True o una sola ROI)
    # 2. Un dizionario {roi_name: nibabel.Nifti1Image}
    if isinstance(mask_img_or_dict, dict):
        logger.info(f"Combinazione di {len(mask_img_or_dict)} maschere parziali ({list(mask_img_or_dict.keys())})...")
        combined = None
        for name, sub_img in mask_img_or_dict.items():
            sub_arr = np.asanyarray(sub_img.dataobj) > 0
            if combined is None:
                combined = sub_arr
            else:
                combined = np.logical_or(combined, sub_arr)
        mask_data = combined.astype(np.uint8)
    elif hasattr(mask_img_or_dict, "get_fdata"):
        mask_data = (np.asanyarray(mask_img_or_dict.dataobj) > 0).astype(np.uint8)
    else:
        raise TypeError(f"Tipo di output imprevisto da TotalSegmentator: {type(mask_img_or_dict)}")

    return mask_data


def crop_heart_cube(
    input_ct_path: str,
    output_crop_path: str,
    margin_vox: int = 10,
    fast: bool = True,
    device: str = "gpu",
    quiet: bool = True,
    save_mask_path: Optional[str] = None,
    save_json_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    1. Carica la TC originale (NIfTI o DICOM).
    2. Segmenta il cuore con TotalSegmentator (fast mode).
    3. Calcola il bounding box 3D del cuore con un margine di voxel.
    4. Ritaglia il volume a piena risoluzione.
    5. Calcola e assegna la nuova matrice affine preservando la geometria 3D reale.
    6. Salva il cubo NIfTI ritagliato ed opzionalmente la maschera e i metadati.

    Args:
        input_ct_path: Percorso al file NIfTI (.nii, .nii.gz) o cartella DICOM.
        output_crop_path: Percorso in cui salvare il cubo ritagliato (.nii.gz).
        margin_vox: Margine in voxel da aggiungere a ogni lato del bounding box.
        fast: Se True, usa il modello veloce a bassa risoluzione (3mm) di TotalSegmentator.
        device: 'gpu', 'cpu' o 'mps'.
        quiet: Se True, sopprime i log dettagliati di TotalSegmentator.
        save_mask_path: Percorso opzionale per salvare la maschera cardiaca ritagliata.
        save_json_path: Percorso opzionale per salvare le info del bounding box in JSON.

    Returns:
        dict con metadati del ritaglio (bbox, dimensioni, volume, voxel spacing).
    """
    logger.info(f"Caricamento CT da: {input_ct_path}")
    ct_img, is_temp, temp_path = convert_dicom_to_nifti_if_needed(input_ct_path)

    try:
        ct_data = ct_img.get_fdata()
        orig_shape = ct_data.shape
        voxel_sizes = ct_img.header.get_zooms()[:3]
        logger.info(f"Dimensioni volume originale: {orig_shape} | Spacing: {voxel_sizes} mm")

        # 2. Segmentazione TotalSegmentator
        mask_data = run_totalsegmentator_heart(
            ct_img=ct_img,
            fast=fast,
            device=device,
            quiet=quiet
        )

        # 3. Coordinate del bounding box
        coords = np.argwhere(mask_data > 0)
        if coords.size == 0:
            raise ValueError("Cuore non rilevato nella scansione CT (nessun voxel attivo).")

        min_coords = coords.min(axis=0)
        max_coords = coords.max(axis=0)

        min_x, min_y, min_z = np.maximum(min_coords - margin_vox, 0)
        max_x, max_y, max_z = np.minimum(max_coords + margin_vox + 1, orig_shape)

        crop_shape = (int(max_x - min_x), int(max_y - min_y), int(max_z - min_z))
        heart_voxels = int(coords.shape[0])
        voxel_volume_cm3 = float(np.prod(voxel_sizes) / 1000.0)
        heart_volume_cm3 = heart_voxels * voxel_volume_cm3

        logger.info(
            f"Cuore rilevato: {heart_voxels:,} voxel "
            f"(~{heart_volume_cm3:.1f} cm³)\n"
            f"  Bounding box grezzo: X=[{min_coords[0]}, {max_coords[0]}], "
            f"Y=[{min_coords[1]}, {max_coords[1]}], Z=[{min_coords[2]}, {max_coords[2]}]\n"
            f"  Bounding box ritaglio (+{margin_vox} vox): "
            f"X=[{min_x}, {max_x}], Y=[{min_y}, {max_y}], Z=[{min_z}, {max_z}]\n"
            f"  Dimensioni cubo ritagliato: {crop_shape}"
        )

        # 4. Ritaglio del volume alla massima risoluzione
        cropped_data = ct_data[min_x:max_x, min_y:max_y, min_z:max_z]

        # 5. Aggiornamento dell'origine nella matrice affine
        # Nuova origine nel mondo = affine[:3, :3] @ offset_voxel + vecchia_origine
        new_affine = ct_img.affine.copy()
        offset = np.array([min_x, min_y, min_z], dtype=float)
        new_affine[:3, 3] = ct_img.affine[:3, :3] @ offset + ct_img.affine[:3, 3]

        # 6. Salvataggio del cubo ritagliato
        out_p = Path(output_crop_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)

        cropped_img = nib.Nifti1Image(
            cropped_data.astype(ct_img.get_data_dtype()),
            new_affine,
            ct_img.header
        )
        nib.save(cropped_img, str(out_p))
        logger.info(f"Cubo salvato con successo in: {out_p}")

        # Opzionale: salva anche la maschera ritagliata
        if save_mask_path:
            mask_p = Path(save_mask_path)
            mask_p.parent.mkdir(parents=True, exist_ok=True)
            cropped_mask = mask_data[min_x:max_x, min_y:max_y, min_z:max_z]
            mask_nii = nib.Nifti1Image(cropped_mask.astype(np.uint8), new_affine, ct_img.header)
            nib.save(mask_nii, str(mask_p))
            logger.info(f"Maschera ritagliata salvata in: {mask_p}")

        # Metadati dell'operazione
        meta = {
            "input_file": str(input_ct_path),
            "output_cube": str(output_crop_path),
            "margin_voxels": margin_vox,
            "original_shape": [int(x) for x in orig_shape],
            "cropped_shape": list(crop_shape),
            "bbox_min": [int(min_x), int(min_y), int(min_z)],
            "bbox_max": [int(max_x), int(max_y), int(max_z)],
            "voxel_spacing_mm": [float(x) for x in voxel_sizes],
            "heart_volume_cm3": round(heart_volume_cm3, 2),
            "heart_voxels": heart_voxels
        }

        if save_json_path:
            json_p = Path(save_json_path)
            json_p.parent.mkdir(parents=True, exist_ok=True)
            with open(json_p, "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2)
            logger.info(f"Metadati salvati in: {json_p}")

        return meta

    finally:
        # Pulizia file temporaneo se convertito da DICOM
        if is_temp and temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(
        description="Ritaglia un cubo 3D centrato sul cuore da una TC toracica con TotalSegmentator."
    )
    parser.add_argument("-i", "--input", required=True, help="Percorso del file NIfTI (.nii.gz) o cartella DICOM")
    parser.add_argument("-o", "--output", required=True, help="Percorso del file NIfTI ritagliato in output (.nii.gz)")
    parser.add_argument("-m", "--margin", type=int, default=10, help="Margine in voxel attorno al cuore (default: 10)")
    parser.add_argument("--device", default="auto", choices=["auto", "gpu", "cpu", "mps"], help="Dispositivo hardware (default: auto)")
    parser.add_argument("--save-mask", default=None, help="Percorso per salvare la maschera del cuore ritagliata (.nii.gz)")
    parser.add_argument("--save-meta", default=None, help="Percorso per salvare i metadati del ritaglio in JSON")
    parser.add_argument("--no-fast", dest="fast", action="store_false", help="Disattiva modalità fast (più lenta ma 1.5mm)")
    parser.set_defaults(fast=True)
    parser.add_argument("--view", action="store_true", help="Apre automaticamente il visualizzatore sul cubo ritagliato")

    args = parser.parse_args()

    meta = crop_heart_cube(
        input_ct_path=args.input,
        output_crop_path=args.output,
        margin_vox=args.margin,
        fast=args.fast,
        device=args.device,
        save_mask_path=args.save_mask,
        save_json_path=args.save_meta
    )

    print("\n" + "=" * 55)
    print("Riepilogo Ritaglio Cuore:")
    print(f"  Shape originale : {meta['original_shape']}")
    print(f"  Shape ritagliato: {meta['cropped_shape']}")
    print(f"  Volume cardiaco : {meta['heart_volume_cm3']} cm³")
    print(f"  File salvato in : {meta['output_cube']}")
    print("=" * 55 + "\n")

    if args.view:
        import subprocess
        viewer_script = Path(__file__).resolve().parent / "nifti_viewer.py"
        cmd = [sys.executable, str(viewer_script), meta["output_cube"]]
        if args.save_mask:
            cmd.extend(["-m", args.save_mask])
        subprocess.run(cmd)


if __name__ == "__main__":
    main()
