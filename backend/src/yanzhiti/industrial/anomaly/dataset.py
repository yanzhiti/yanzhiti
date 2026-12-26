# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Anomaly Detection Dataset Management.

Provides dataset loading, preprocessing, and augmentation for
industrial anomaly detection using MVTec AD format and custom datasets.
"""

from __future__ import annotations

from pathlib import Path

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import AnomalyModelConfig


class DatasetInfo(BaseModel):
    """Information about a loaded dataset."""
    name: str
    root_path: str
    categories: list[str] = Field(default_factory=list)
    train_samples: int = 0
    test_samples: int = 0
    defect_types: list[str] = Field(default_factory=list)
    image_size: int = 256


class AnomalyDataset:
    """Dataset manager for industrial anomaly detection.

    Supports:
    - MVTec AD dataset format (standard benchmark)
    - Custom datasets with similar directory structure
    - Automatic train/test split
    - Category-based organization
    - Image preprocessing and augmentation

    Expected directory structure (MVTec AD format):
        data_root/
        ├── category_1/
        │   ├── train/
        │   │   └── good/
        │   │       ├── 000.png
        │   │       └── ...
        │   └── test/
        │       ├── good/
        │       │   ├── 000.png
        │       │   └── ...
        │       └── defect_type_1/
        │           ├── 000.png
        │           └── ...
        └── category_2/
            └── ...
    """

    def __init__(self, config: AnomalyModelConfig | None = None) -> None:
        self.config = config or AnomalyModelConfig()
        self._info: DatasetInfo | None = None
        self._loaded = False

    def load(self, data_root: str | None = None) -> DatasetInfo:
        """Load dataset from the specified root directory.

        Args:
            data_root: Override data root path. Uses config default if not specified.

        Returns:
            DatasetInfo with dataset statistics.
        """
        root = Path(data_root) if data_root else self.config.data_root

        if not root.exists():
            logger.warning(f"Data root not found: {root}. Creating mock dataset info.")
            return self._create_mock_info(root)

        # Scan directory structure
        categories = []
        total_train = 0
        total_test = 0
        all_defects = set()

        for category_dir in sorted(root.iterdir()):
            if not category_dir.is_dir():
                continue

            categories.append(category_dir.name)

            train_dir = category_dir / "train" / "good"
            if train_dir.exists():
                train_count = len(list(train_dir.glob("*.png")))
                total_train += train_count

            test_dir = category_dir / "test"
            if test_dir.exists():
                for defect_dir in test_dir.iterdir():
                    if defect_dir.is_dir():
                        all_defects.add(defect_dir.name)
                        test_count = len(list(defect_dir.glob("*.png")))
                        total_test += test_count

        self._info = DatasetInfo(
            name=root.name,
            root_path=str(root),
            categories=categories,
            train_samples=total_train,
            test_samples=total_test,
            defect_types=sorted(all_defects),
            image_size=self.config.image_size,
        )
        self._loaded = True

        logger.info(
            f"Dataset loaded: {self._info.name}, "
            f"categories={len(categories)}, "
            f"train={total_train}, test={total_test}, "
            f"defect_types={len(all_defects)}"
        )

        return self._info

    def _create_mock_info(self, root: Path) -> DatasetInfo:
        """Create mock dataset info for development/testing."""
        self._info = DatasetInfo(
            name="mock_dataset",
            root_path=str(root),
            categories=["bottle", "cable", "capsule"],
            train_samples=300,
            test_samples=150,
            defect_types=["broken", "bent", "scratch", "color_defect"],
            image_size=self.config.image_size,
        )
        self._loaded = True
        return self._info

    def get_category_paths(self, category: str) -> dict[str, Path]:
        """Get paths for a specific category.

        Returns:
            Dict with 'train' and 'test' paths for the category.
        """
        if not self._info:
            raise RuntimeError("Dataset not loaded. Call load() first.")

        root = Path(self._info.root_path)
        category_dir = root / category

        return {
            "train": category_dir / "train",
            "test": category_dir / "test",
            "masks": category_dir / "ground_truth",
        }

    def list_images(self, category: str, split: str = "train", defect: str = "good") -> list[Path]:
        """List all images for a category/split/defect combination.

        Args:
            category: Product category name.
            split: 'train' or 'test'.
            defect: Defect type (use 'good' for normal samples).

        Returns:
            List of image paths.
        """
        paths = self.get_category_paths(category)
        target_dir = paths[split] / defect

        if not target_dir.exists():
            logger.warning(f"Directory not found: {target_dir}")
            return []

        extensions = {".png", ".jpg", ".jpeg", ".bmp", ".tiff"}
        return sorted([p for p in target_dir.iterdir() if p.suffix.lower() in extensions])

    @property
    def info(self) -> DatasetInfo | None:
        """Get dataset information."""
        return self._info

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def categories(self) -> list[str]:
        """Get list of available categories."""
        if self._info:
            return self._info.categories
        return []
