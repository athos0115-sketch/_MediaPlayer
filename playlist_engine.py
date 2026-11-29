"""MediaPlayer 전용 순수 재생목록·셔플·반복 상태 엔진."""

import os
import random

from natsort import natsorted

from storage import SUPPORTED_EXTS

REPEAT_MODES = ("none", "all", "one")


class PlaylistEngine:
    """재생목록 수집·중복 제거·편집·셔플·반복 인덱스 계산을 담당하는 상태 머신."""

    def __init__(self, is_shuffle: bool = False, repeat_mode: str = "none") -> None:
        """재생목록 엔진의 셔플 및 반복 모드를 초기화한다."""
        self.items: list[str] = []
        self.current_index: int = -1
        self.is_shuffle: bool = bool(is_shuffle)
        self._repeat_mode: str = repeat_mode if repeat_mode in REPEAT_MODES else "none"
        self.shuffle_order: list[int] = []
        self.shuffle_pos: int = -1

    @property
    def repeat_mode(self) -> str:
        """현재 반복 모드('none', 'all', 'one')를 반환한다."""
        return self._repeat_mode

    @repeat_mode.setter
    def repeat_mode(self, value: str) -> None:
        """유효한 반복 모드만 허용해 설정한다."""
        self._repeat_mode = value if value in REPEAT_MODES else "none"

    @property
    def is_repeat_all(self) -> bool:
        """전체 반복 활성화 여부를 반환한다."""
        return self._repeat_mode == "all"

    @is_repeat_all.setter
    def is_repeat_all(self, value: bool) -> None:
        """전체 반복 플래그에 따라 반복 모드를 'all' 또는 'none'으로 설정한다."""
        self._repeat_mode = "all" if value else "none"

    def collect_supported_paths(self, paths_list) -> list[str]:
        """폴더를 재귀 탐색하고 지원 확장자 파일만 추출해 자연 정렬로 반환한다."""
        collected: list[str] = []
        for path in paths_list:
            if not path:
                continue
            clean_path = os.path.normpath(str(path).strip('"').strip("'"))
            if os.path.isdir(clean_path):
                folder_files: list[str] = []
                for root, _, files in os.walk(clean_path):
                    for filename in files:
                        ext = os.path.splitext(filename)[1].lower()
                        if ext in SUPPORTED_EXTS:
                            folder_files.append(os.path.normpath(os.path.join(root, filename)))
                collected.extend(natsorted(folder_files))
            elif os.path.isfile(clean_path):
                ext = os.path.splitext(clean_path)[1].lower()
                if ext in SUPPORTED_EXTS:
                    collected.append(clean_path)
        return natsorted(collected)

    def append_paths(self, paths_list) -> tuple[int, int, bool]:
        """지원 파일을 기존 목록 순서를 유지한 채 중복 제거 후 추가하고 결과를 반환한다."""
        was_empty = len(self.items) == 0
        collected = self.collect_supported_paths(paths_list)
        if not collected:
            return 0, len(self.items), was_empty

        current_file = (
            self.items[self.current_index]
            if (0 <= self.current_index < len(self.items))
            else None
        )

        seen = {os.path.normcase(os.path.abspath(p)) for p in self.items}
        added_count = 0
        for item in collected:
            norm_key = os.path.normcase(os.path.abspath(item))
            if norm_key not in seen:
                seen.add(norm_key)
                self.items.append(item)
                added_count += 1

        if current_file is not None and not (
            0 <= self.current_index < len(self.items)
            and self.items[self.current_index] == current_file
        ):
            if current_file in self.items:
                self.current_index = self.items.index(current_file)
            else:
                self.current_index = -1

        self.rebuild_shuffle_order(keep_current=True)
        return added_count, len(self.items), was_empty

    def remove_indices(self, indices: list[int]) -> tuple[int, bool]:
        """지정 인덱스를 내림차순으로 제거하고 current_index 및 셔플 순서를 갱신한다."""
        n = len(self.items)
        valid = sorted({idx for idx in indices if 0 <= idx < n}, reverse=True)
        if not valid:
            return 0, False

        old_current = self.current_index
        current_removed = old_current in valid

        for idx in valid:
            del self.items[idx]

        if not self.items:
            self.current_index = -1
        elif old_current >= 0:
            removed_before = sum(1 for idx in valid if idx < old_current)
            next_idx = old_current - removed_before
            if current_removed:
                self.current_index = min(next_idx, len(self.items) - 1)
            else:
                self.current_index = next_idx

        self.rebuild_shuffle_order(keep_current=True)
        return len(valid), current_removed

    def clear(self) -> None:
        """재생목록과 현재 위치·셔플 상태를 모두 초기화한다."""
        self.items = []
        self.current_index = -1
        self.shuffle_order = []
        self.shuffle_pos = -1

    def move_item(self, index: int, delta: int) -> int:
        """항목의 순서를 delta만큼 이동시키고 current_index·셔플 순서를 보정한다."""
        n = len(self.items)
        if n == 0 or not (0 <= index < n):
            return -1

        target_index = max(0, min(n - 1, index + delta))
        if target_index == index:
            return index

        item = self.items.pop(index)
        self.items.insert(target_index, item)

        def _remap(pos: int) -> int:
            if pos == index:
                return target_index
            if index < pos <= target_index:
                return pos - 1
            if target_index <= pos < index:
                return pos + 1
            return pos

        if 0 <= self.current_index < n:
            self.current_index = _remap(self.current_index)

        if len(self.shuffle_order) == n:
            self.shuffle_order = [_remap(i) for i in self.shuffle_order]
            if 0 <= self.current_index < n and self.current_index in self.shuffle_order:
                self.shuffle_pos = self.shuffle_order.index(self.current_index)
        elif self.is_shuffle:
            self.rebuild_shuffle_order(keep_current=True)

        return target_index

    def rebuild_shuffle_order(self, keep_current: bool = True) -> None:
        """셔플 재생 순서를 재구성하며 필요 시 현재 재생 항목을 첫 위치에 유지한다."""
        n = len(self.items)
        if n == 0:
            self.shuffle_order = []
            self.shuffle_pos = -1
            return

        indices = list(range(n))
        if keep_current and (0 <= self.current_index < n):
            indices.remove(self.current_index)
            random.shuffle(indices)
            self.shuffle_order = [self.current_index] + indices
            self.shuffle_pos = 0
        else:
            random.shuffle(indices)
            self.shuffle_order = indices
            self.shuffle_pos = 0

    def cycle_repeat_mode(self) -> str:
        """반복 모드를 none -> all -> one 순서로 순환 전환한다."""
        idx = REPEAT_MODES.index(self._repeat_mode)
        self._repeat_mode = REPEAT_MODES[(idx + 1) % len(REPEAT_MODES)]
        return self._repeat_mode

    def compute_next_index(self, forward: bool = True, manual: bool = False) -> int:
        """현재 재생 모드(셔플/순차/반복)에 따라 다음 재생 인덱스를 계산한다."""
        n = len(self.items)
        if n == 0:
            return -1

        if not manual and self._repeat_mode == "one" and 0 <= self.current_index < n:
            return self.current_index

        if self.is_shuffle:
            if len(self.shuffle_order) != n:
                self.rebuild_shuffle_order(keep_current=True)

            if not (0 <= self.current_index < n):
                self.shuffle_pos = 0 if forward else (n - 1)
                return self.shuffle_order[self.shuffle_pos]

            if self.current_index in self.shuffle_order:
                self.shuffle_pos = self.shuffle_order.index(self.current_index)
            else:
                self.shuffle_pos = 0

            step = 1 if forward else -1
            next_pos = self.shuffle_pos + step
            if 0 <= next_pos < n:
                self.shuffle_pos = next_pos
                return self.shuffle_order[self.shuffle_pos]

            if manual or self._repeat_mode == "all":
                self.rebuild_shuffle_order(keep_current=False)
                self.shuffle_pos = 0 if forward else (n - 1)
                return self.shuffle_order[self.shuffle_pos]
            return -1

        if not (0 <= self.current_index < n):
            return 0 if forward else (n - 1)

        step = 1 if forward else -1
        next_idx = self.current_index + step
        if 0 <= next_idx < n:
            return next_idx
        if manual or self._repeat_mode == "all":
            return 0 if forward else (n - 1)
        return -1
