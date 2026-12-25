# Plan

## Implementation
1. [x] Create the repository
2. [x] Download and run the PDBMine database
3. [ ] Run PDBMine server and make queries
4. [ ] Collect Ramachandran KDE plots w/ 3, 5, 7 window sizes for each data used for training and validation.
5. [ ] Collect CASP data for blind-testing the model.
6. [ ] Implement the model and experiments
    - [ ] Data loader
    - [ ] Ramachandran plot discretizer code
    - [ ] KDE feature extractor model
    - [ ] Amino Acid encoder
    - [ ] Attention layer
    - [ ] Dihedral angle classifier
    - [ ] NeRF (Dihedral -> polypeptide)
7. [ ] Testing model with CASP data

## Literature Review
- [ ] OpenFold
- [ ] FastFold
- [ ] SimpleFold
- [ ] ESMFold
- [ ] OpenProteinSet
