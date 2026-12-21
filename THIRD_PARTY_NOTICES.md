# Third-party notices

## CAMeL Tools

- Project: <https://github.com/CAMeL-Lab/camel_tools>
- Package used: `camel-tools 1.6.0`
- Source code license: MIT
- Data package used: `morphology-db-msa-r13` / `calima-msa-r13`
- Data license reported by CAMeL's catalogue: GPL v2
- Purpose in 阿语阅读台: local Modern Standard Arabic token and morphological analysis candidates.

The data package is downloaded separately by `setup.ps1` into CAMeL's application-data directory and is not copied into this source tree. If 阿语阅读台 is redistributed with that database, review GPL v2 obligations with the rest of the distribution.

## Python packages

Flask, python-docx, httpx, NumPy, pandas, scikit-learn, SciPy and the other packages in `requirements.txt` remain under their respective upstream licenses. CAMeL's optional training dependencies (`torch`, `transformers`, `editdistance`) are not required for the local analyzer and are not installed by `setup.ps1`.

