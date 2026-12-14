"""Resolve a version's declared format independently of the deduplicated blob."""
from pathlib import PurePosixPath

from sqlalchemy.orm import Session

from . import models
from .storage import safe_extension


def version_suffix(session: Session, version: models.FileVersion,
                   stored: models.StoredObject) -> str:
    material = session.get(models.Material, version.material_id)
    if material is not None and material.intake_item_id is not None:
        item = session.get(models.IntakeItem, material.intake_item_id)
        if item is not None and item.case_id == version.case_id:
            declared = safe_extension(item.relative_source)
            if declared != ".bin" or PurePosixPath(item.relative_source).suffix:
                return declared
    return safe_extension(stored.relative_path)
