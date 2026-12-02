"""게임 상태 머신 (ADR-0005). 화면·사운드와 분리돼 있어 시간을 주입해 테스트할 수 있다."""
from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass, replace
from typing import Callable

from .config import GameConfig
from .model import Person
from .players import ALIVE, FINISHED, OUT, Player, PlayerRegistry, overlap_ratio

TITLE, LOBBY, COUNTDOWN, GREEN, RED, RESULT = "TITLE", "LOBBY", "COUNTDOWN", "GREEN", "RED", "RESULT"


@dataclass
class Event:
    kind: str                 # "chant" | "turn" | "snap" | "shot" | "win" | "beep" | "end"
    player: Player | None = None
    speed: float = 1.0
    reason: str = ""          # turn: "" | "rush"(너무 빨리 다가와서 돌아봄)


class Game:
    def __init__(self, cfg: GameConfig, prepare_chant: Callable[[float], float],
                 rng: random.Random | None = None,
                 stop_voice_s: Callable[[], float] | None = None):
        self.cfg = cfg
        self.prepare_chant = prepare_chant  # GREEN마다 호출: 목소리를 정하고 구호 길이(초)를 돌려줌
        self.stop_voice_s = stop_voice_s    # RED마다 호출: 이번 '멈춰!' 말소리 길이(초). 판정은 그 뒤부터
        self.rng = rng or random.Random()
        self.registry = PlayerRegistry(cfg.judge_params())
        self.state = TITLE
        self.state_since = 0.0
        self.state_until = 0.0
        self.game_start = 0.0
        self.speed = 1.0
        self.round = 0              # 지금까지 시작한 GREEN 횟수
        self.chant_full = 0.0       # 이번 구호 전체 길이 (끊겨도 원래 길이, 화면 가사 진행용)
        self.cut = False            # 이번 구호가 중간에 끊기는지 (화면에는 미리 알리지 않음)
        self.snap_at: float | None = None  # 돌아선 직후 다시 돌아볼 시각
        self.red_reason = ""        # 이번 RED가 시작된 이유: "" | "snap" | "rush" (화면 안내용)
        self.rush_speed = 0.0       # 디버그 표시용: 이번 GREEN에서 측정한 가장 빠른 접근 속도(m/s)
        self._heights: dict[int, deque] = {}  # 참가자 번호 → 최근 (시각, 키/화면높이)
        self.events: list[Event] = []
        self.last_beep = -1
        self.winner: Player | None = None
        self._now = 0.0

    # ---- 전이 ----
    def _enter(self, state: str, now: float, duration: float = 0.0) -> None:
        self.state, self.state_since, self.state_until = state, now, now + duration

    def to_title(self, now: float) -> None:
        """처음 화면(설정·난이도)으로. 게임 중에 불러도 남은 소리 이벤트·재확인 예약을 버린다."""
        self.registry.reset()
        self.winner = None
        self.events.clear()
        self.snap_at = None
        self._enter(TITLE, now)

    def to_lobby(self, now: float) -> None:
        self.registry.reset()
        self.winner = None
        self._enter(LOBBY, now)

    def start(self, now: float) -> bool:
        """LOBBY에서 참가자를 확정하고 카운트다운을 시작한다."""
        if self.state != LOBBY or not self.registry.players:
            return False
        self.registry.lock()
        self.last_beep = -1
        self.round = 0
        self._enter(COUNTDOWN, now, self.cfg.countdown_s)
        return True

    def _pick_speed(self) -> float:
        speeds = sorted(self.cfg.chant_speeds)
        if self.cfg.rules().accelerate:
            # 2라운드마다 가장 느린 속도를 하나씩 후보에서 뺀다 (최소 2개는 남김)
            speeds = speeds[min(self.round // 2, max(0, len(speeds) - 2)):]
        return self.rng.choice(speeds)

    def _green(self, now: float, from_red: bool) -> None:
        rules = self.cfg.rules()
        self.speed = self._pick_speed()
        self.chant_full = self.prepare_chant(self.speed)
        self.cut = self.round > 0 and self.rng.random() < rules.fake_chance
        duration = self.chant_full * (self.rng.uniform(0.4, 0.75) if self.cut else 1.0)
        self.snap_at = (now + self.rng.uniform(0.35, 0.7)
                        if from_red and self.rng.random() < rules.snap_chance else None)
        self.round += 1
        self._heights.clear()
        self.rush_speed = 0.0
        self._enter(GREEN, now, duration)
        self.events.append(Event("chant", speed=self.speed))

    def _red(self, now: float, snap: bool = False, reason: str = "") -> None:
        # 판정 유예 = '멈춰!' 목소리 길이 + 난이도별 여유. +/- 로 바꾼 임계값 등 나머지는 그대로 둔다
        voice_s = self.stop_voice_s() if self.stop_voice_s else None
        if voice_s is not None:
            grace = self.cfg.judge_params(voice_s).grace_ms
            self.registry.params = replace(self.registry.params, grace_ms=grace)
        for pl in self.registry.alive:
            pl.judge.params = self.registry.params
            pl.judge.reset()
            pl.last_score = None
        rules = self.cfg.rules()
        self.snap_at = None
        self.red_reason = "snap" if snap else reason
        self._enter(RED, now, self.rng.uniform(rules.red_min_s, rules.red_max_s))
        self.events.append(Event("snap" if snap else "turn", reason=reason))

    def _end(self, now: float) -> None:
        self._enter(RESULT, now)
        self.events.append(Event("end"))

    def _shoot(self, pl: Player, reason: str) -> None:
        pl.status, pl.reason = OUT, reason
        self.events.append(Event("shot", player=pl))

    # ---- 입력 ----
    @property
    def time_left(self) -> float:
        if self.state in (GREEN, RED):
            return max(0.0, self.cfg.time_limit_s - (self._now - self.game_start))
        return self.cfg.time_limit_s

    def on_detection(self, persons: list[Person], now: float,
                     frame_size: tuple[int, int] | None = None) -> None:
        """frame_size=(너비, 높이). 없으면 접근 속도 측정과 '화면 이탈' 탈락을 하지 않는다."""
        self._now = now
        if self.state == LOBBY:
            self.registry.preview(persons, now)
            return
        if self.state not in (COUNTDOWN, GREEN, RED):
            return
        was_visible = {pl.number: pl.visible for pl in self.registry.players}
        matched = self.registry.update(persons, now)
        occluded = {pl.number for pl, person in matched
                    if self._occluded(person, persons)}
        if self.state == GREEN:
            self._check_rush(matched, occluded, now, frame_size)
            return
        if self.state != RED:
            return
        ms = (now - self.state_since) * 1000.0
        for pl, person in matched:
            if pl.status != ALIVE:
                continue
            if pl.number in occluded or not was_visible.get(pl.number, True):
                # 다른 사람에게 가려졌거나 막 다시 잡힌 순간: 박스·관절이 튀므로 판정하지 않고 기준 자세를 새로 잡는다
                pl.judge.reset()
                pl.last_score = None
                continue
            res = pl.judge.update(person.keypoints, person.bbox, ms)
            pl.last_score = res.score
            if res.eliminated:
                self._shoot(pl, "움직임 감지")
        if ms >= self.registry.params.grace_ms and frame_size:
            for pl in self.registry.alive:
                gone = (now - pl.last_seen) * 1000.0 > self.cfg.missing_out_ms
                if not pl.visible and gone and self._at_edge(pl, frame_size):
                    self._shoot(pl, "화면 이탈")  # 화면 안에서 안 잡히는 것(겹침·흔들림)은 탈락시키지 않는다
        if not self.registry.alive:
            self._end(now)

    def _occluded(self, person: Person, persons: list[Person]) -> bool:
        return any(overlap_ratio(person.bbox, other.bbox) > self.cfg.occlusion_ratio
                   for other in persons if other is not person)

    def _at_edge(self, pl: Player, frame_size: tuple[int, int]) -> bool:
        w = frame_size[0]
        m = self.cfg.edge_margin * w
        return pl.bbox[0] <= m or pl.bbox[2] >= w - m

    def _check_rush(self, matched, occluded, now: float, frame_size) -> None:
        """구호 중 너무 빨리 다가오면 바로 돌아본다. 화면 속 키(h, 화면 높이 비율)가 커지는 속도로
        실제 접근 속도를 추정: v ≈ cam_scale · (dh/dt) / h²  (멀리서도 가까이서도 같은 기준)."""
        limit = self.cfg.rules().rush_speed
        if not limit or not frame_size or now - self.state_since < 0.4:
            return
        fh = frame_size[1]
        for pl, person in matched:
            if pl.status != ALIVE:
                continue
            hist = self._heights.setdefault(pl.number, deque())
            if pl.number in occluded:
                hist.clear()  # 가려지면 키가 튀므로 처음부터 다시 잰다
                continue
            hist.append((now, person.height / fh))
            while hist and now - hist[0][0] > 0.8:
                hist.popleft()
            if len(hist) < 6 or hist[-1][0] - hist[0][0] < 0.4:
                continue
            k = len(hist) // 3
            t1 = sum(t for t, _ in list(hist)[:k]) / k
            h1 = sum(h for _, h in list(hist)[:k]) / k
            t2 = sum(t for t, _ in list(hist)[-k:]) / k
            h2 = sum(h for _, h in list(hist)[-k:]) / k
            hm = (h1 + h2) / 2
            if t2 <= t1 or hm <= 0:
                continue
            speed = self.cfg.cam_scale * (h2 - h1) / (t2 - t1) / (hm * hm)
            self.rush_speed = max(self.rush_speed, speed)
            if speed > limit:
                self._red(now, reason="rush")
                return

    def press_button(self, now: float) -> Player | None:
        """승리 버튼: 지금 보이는 생존자 중 카메라에 가장 가까운(가장 큰) 사람이 누른 것으로 본다."""
        if self.state not in (GREEN, RED):
            return None
        candidates = [p for p in self.registry.alive if p.visible]
        if not candidates:
            return None
        pl = max(candidates, key=lambda p: p.height)
        pl.status, pl.reason = FINISHED, "버튼 도착"
        self.winner = self.winner or pl
        self.events.append(Event("win", player=pl))
        if self.cfg.button_ends_game or not self.registry.alive:
            self._end(now)
        return pl

    # ---- 시간 진행 ----
    def update(self, now: float) -> None:
        self._now = now
        if self.state == COUNTDOWN:
            remaining = int(self.state_until - now) + 1
            if remaining != self.last_beep and remaining > 0:
                self.last_beep = remaining
                self.events.append(Event("beep"))
            if now >= self.state_until:
                self.game_start = now
                self._green(now, from_red=False)
            return
        if self.state not in (GREEN, RED):
            return
        if now - self.game_start >= self.cfg.time_limit_s:
            for pl in self.registry.alive:
                self._shoot(pl, "시간 초과")
            self._end(now)
            return
        if self.state == GREEN and self.snap_at is not None and now >= self.snap_at:
            self._red(now, snap=True)  # 돌아선 척하다 다시 돌아봄
            return
        if now >= self.state_until:
            if self.state == GREEN:
                self._red(now)
            else:
                self._green(now, from_red=True)

    def pop_events(self) -> list[Event]:
        ev, self.events = self.events, []
        return ev
