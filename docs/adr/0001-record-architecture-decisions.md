# 1. Record architecture decisions

Status: accepted

We record each significant technical decision as a short ADR in this folder: the context, the decision and its consequences.

# 2. Copy model code instead of depending on the training repo

Status: accepted

`hybrid50m/model.py` and `core.py` are copied from Distil_50M_SLM. The training repo is not a package, and copying keeps CI free of cross-repo access. Changes to the model code must be synced by hand.
