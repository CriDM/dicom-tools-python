# Setup degli Ambienti Conda

In questo progetto sono presenti due script Python principali (`masterizzatore.py` e `viewer_dicom.py`), ciascuno con i propri requisiti. Per gestire le dipendenze in modo pulito e isolato, abbiamo utilizzato `conda`.

Di seguito le istruzioni per ricreare gli ambienti.

---

## 1. Ambiente per il Masterizzatore (Estrazione DICOM da DVD)
Questo script ha dipendenze molto leggere, serve principalmente per leggere i metadati DICOM e organizzare i file.

**Creazione e attivazione dell'ambiente:**
```bash
conda create -n cardiologia python=3.11 -y
conda activate cardiologia
```

**Installazione dipendenze:**
```bash
pip install pydicom
```

**Avvio dell'applicazione:**
```bash
python masterizzatore.py
```

---

## 2. Ambiente per il Viewer 2D/3D
Lo script `viewer_dicom.py` richiede librerie aggiuntive per la manipolazione degli array e il rendering grafico 3D.

**Creazione e attivazione dell'ambiente:**
```bash
conda create -n viewer_dicom python=3.11 -y
conda activate viewer_dicom
```

**Installazione dipendenze:**
```bash
pip install pydicom numpy matplotlib pyvista vtk
```

**Avvio dell'applicazione:**
```bash
python viewer_dicom.py
```

---

## 💡 Consiglio: Unico ambiente
Se preferisci non avere due ambienti separati, puoi semplicemente usare l'ambiente `cardiologia` per tutto, aggiungendo le librerie grafiche:

```bash
conda activate cardiologia
pip install pydicom numpy matplotlib pyvista vtk
```

## Comandi Utili Conda
- **Lista degli ambienti:** `conda env list`
- **Uscire dall'ambiente corrente:** `conda deactivate`
- **Eliminare un ambiente:** `conda env remove -n NOME_AMBIENTE`
