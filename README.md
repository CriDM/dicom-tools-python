# DICOM Tools Python

Questo repository contiene strumenti in Python sviluppati per l'elaborazione, la visualizzazione e l'estrazione di metadati da immagini mediche nel formato DICOM. Il progetto è stato sviluppato come parte di un lavoro di tesi.

## Contenuto del Repository

Il progetto è composto da due script principali:

### 1. `viewer_dicom.py`
Un'applicazione con interfaccia grafica (GUI) costruita in Tkinter per la visualizzazione di immagini TAC cardiologiche o altre serie DICOM.
*   **Caricamento Dati**: Seleziona una cartella contenente file DICOM e raggruppa automaticamente le serie disponibili.
*   **Visualizzazione 2D**: Utilizza Matplotlib per mostrare le singole fette (slices) della serie. Supporta la regolazione dinamica di Luminosità e Contrasto (Window/Level) tramite il trascinamento del mouse.
*   **Visualizzazione 3D** (predisposizione): Utilizza PyVista e VTK per il rendering tridimensionale dei volumi DICOM.

### 2. `masterizzatore.py`
Uno script progettato per gestire cartelle DICOM e `DICOMDIR` (tipicamente presenti su CD/DVD medici).
*   **Lettura DICOMDIR**: Analizza automaticamente la struttura di un indice `DICOMDIR`.
*   **Estrazione Metadati**: Estrae informazioni chiave dai tag DICOM (come Dati Paziente, Accession Number, Study UID, parametri di esposizione, matrice, e pixel spacing).
*   **Sanificazione Dati**: Rimuove caratteri non validi dai nomi per un salvataggio sicuro dei file.

## Requisiti e Dipendenze

Per eseguire gli script, è necessario avere installato Python e le seguenti librerie. Puoi installarle tramite `pip`:

```bash
pip install pydicom numpy matplotlib pyvista vtk
```

*(Nota: Tkinter è generalmente incluso nell'installazione standard di Python).*

## Utilizzo

### Eseguire il Viewer 2D/3D
Per avviare l'applicazione di visualizzazione:
```bash
python viewer_dicom.py
```
Dall'interfaccia:
1. Clicca su **"1. Seleziona Cartella Paziente"** e scegli una directory contenente immagini DICOM.
2. Scegli la serie se ne vengono rilevate di multiple.
3. Clicca su **"2. Apri Slicer 2D"** per visualizzare le slice o **"3. Apri Rendering 3D"** per il volume tridimensionale.

### Eseguire lo script di estrazione (Masterizzatore)
Questo script contiene diverse funzioni di utilità che possono essere importate o eseguite. Per estrarre i metadati da un file DICOM:
```python
from masterizzatore import estrai_metadati_singolo

metadati = estrai_metadati_singolo("percorso/del/file.dcm")
print(metadati)
```

## Note
Sviluppato per fini accademici/tesi. Non destinato all'uso diagnostico clinico.
