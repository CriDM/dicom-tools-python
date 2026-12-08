# DICOM Tools Python

Questo repository contiene strumenti in Python sviluppati per l'elaborazione, la visualizzazione e l'estrazione di metadati da immagini mediche nel formato DICOM. Il progetto è stato sviluppato come parte di un lavoro di tesi.

## Contenuto del Repository

Il progetto è composto da una suite di script sviluppati per analizzare e aggregare i dati clinici. Gli strumenti principali sono:

### 1. Elaborazione e Navigazione Dati
*   **`viewer_dicom.py`**: Un'applicazione con interfaccia grafica (GUI) costruita in Tkinter per la visualizzazione di immagini TAC cardiologiche. Supporta la regolazione dinamica di Luminosità/Contrasto (Window/Level) e la visualizzazione 3D tramite PyVista.
*   **`crop_dicom.py`**: Applicazione per il ritaglio (cropping) di volumi DICOM. Permette di selezionare una Regione di Interesse (ROI) come il cuore e di esportarla in formato Numpy, NIfTI o DICOM.
*   **`masterizzatore.py`**: Utility progettata per gestire i CD/DVD medici, leggendo automaticamente la struttura del `DICOMDIR` per estrarre metadati chiave ed esportarli.

### 2. Estrazione Metadati
*   **`anonimizzatore.py`**: Il "core" per l'estrazione dei metadati DICOM (es. tag tecnici e anagrafici) e la loro pulizia. Definisce la struttura universale dei dati condivisa dagli altri tool.
*   **`generatore_json_dicom.py`**: Scansiona la cartella di un paziente, estrae le informazioni DICOM essenziali tramite l'anonimizzatore e salva un file di riepilogo `info_tac.json` direttamente all'interno della cartella del paziente.
*   **`estrattore_csv.py`**: Un'interfaccia grafica che aggrega e appiattisce tutti i file `info_tac.json` trovati in un'intera radice in un unico file CSV, perfetto per l'importazione nei software di analisi statistica.

### 3. Analisi e Classificazione Serie (Esami)
*   **`analizzatore_esami_csv.py`**: Analizza in tempo reale le cartelle dei pazienti, rilevando le varie Serie DICOM presenti (es. Scout, Venosa, CCTA). Estrae la modalità e conta il numero di file (es. `[CT] Venosa (250 file)`), scrivendo immediatamente i risultati riga per riga su un file CSV `riepilogo_esami-*.csv`.
*   **`unificatore_esami.py`**: Utility avanzata per il data-preparation. Prende i file CSV generati dall'analizzatore e li unisce in un unico **dataset Pivot**. Raggruppa in automatico e somma i referti generati dal software medico (es. `TAVIReport`, `VAReport`, `ECG Report`) in singole colonne cumulative pulite, pronte per l'addestramento di modelli di Machine Learning o l'analisi.

## Requisiti e Dipendenze

Per eseguire gli script, è necessario avere installato Python e le seguenti librerie. Puoi installarle tramite `pip`:

```bash
pip install pydicom numpy matplotlib pyvista vtk nibabel
```

*(Nota: Tkinter è generalmente incluso nell'installazione standard di Python).*

## Utilizzo

### Eseguire le Utility di Analisi Dati
Tutti gli script di elaborazione dati (es. *Analizzatore*, *Estrattore*, *Unificatore*) sono dotati di una semplice interfaccia grafica.

Avvia ad esempio l'analizzatore:
```bash
python analizzatore_esami_csv.py
```
1. L'interfaccia si aprirà e ti chiederà di selezionare la cartella "radice" contenente i dati dei pazienti.
2. Scegli dove salvare il file generato.
3. Segui il log a schermo e la barra di progresso in tempo reale.

### Eseguire lo script di estrazione (Masterizzatore)
Questo script contiene diverse funzioni di utilità che possono essere importate o eseguite. Per estrarre i metadati da un file DICOM:
```python
from masterizzatore import estrai_metadati_singolo

metadati = estrai_metadati_singolo("percorso/del/file.dcm")
print(metadati)
```

## Note
Sviluppato per fini accademici/tesi. Non destinato all'uso diagnostico clinico.
