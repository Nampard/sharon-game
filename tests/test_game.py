import random

import numpy as np

from mugunghwa.config import DIFFICULTIES, GameConfig, Rules
from mugunghwa.game import COUNTDOWN, GREEN, LOBBY, RED, RESULT, Game
from mugunghwa.model import Person
from mugunghwa.players import FINISHED, OUT


def person(tid, x0, h=300.0, dx=0.0):
    kp = np.zeros((17, 3))
    kp[:, 0] = x0 + np.linspace(-30, 30, 17)
    kp[:, 1] = 100 + np.linspace(0, h, 17)
    kp[:, 2] = 0.9
    kp[[9, 10], 0] += dx
    return Person(tid, np.array([x0 - 50, 100, x0 + 50, 100 + h]), kp)


class FixedRulesConfig(GameConfig):
    """테스트용: 술래 행동을 고정(RED 3초, 페이크 없음)."""
    _rules = Rules(3.0, 3.0)

    def rules(self):
        return self._rules


def new_game(rules=None, **kw):
    cfg = FixedRulesConfig(countdown_s=1, chant_speeds=[1.0], difficulty="easy", **kw)
    if rules:
        cfg._rules = rules
    return Game(cfg, prepare_chant=lambda s: 2.0, rng=random.Random(0))


def to_red(g, persons):
    g.to_lobby(0)
    g.on_detection(persons, 0)
    assert g.start(0)
    g.update(0.0)
    assert g.state == COUNTDOWN
    g.update(1.0)
    assert g.state == GREEN
    g.update(3.0)
    assert g.state == RED
    return 3.0


def test_lobby_numbers_left_to_right_and_ignores_newcomers():
    g = new_game()
    g.to_lobby(0)
    g.on_detection([person(7, 600), person(3, 200)], 0)
    assert [(p.number, p.track_id) for p in g.registry.players] == [(1, 3), (2, 7)]
    g.start(0)
    g.on_detection([person(3, 200), person(7, 600), person(99, 1000)], 0.1)
    assert len(g.registry.players) == 2


def test_moving_in_red_gets_shot_still_survives():
    g = new_game()
    t = to_red(g, [person(1, 200), person(2, 600)])
    for i in range(40):                    # 쉬움: '멈춰' 뒤 1.2초 유예 + 기준 자세 3프레임 후부터 판정
        now = t + 0.1 + i * 0.07
        dx = 40 if now > t + 1.6 else 0
        g.on_detection([person(1, 200), person(2, 600, dx=dx)], now)
    p1, p2 = g.registry.players
    assert p1.status != OUT
    assert p2.status == OUT and p2.reason == "움직임 감지"
    assert any(e.kind == "shot" and e.player is p2 for e in g.pop_events())


def test_moving_in_green_is_fine():
    g = new_game()
    g.to_lobby(0)
    g.on_detection([person(1, 200)], 0)
    g.start(0)
    g.update(1.0)
    for i in range(10):
        g.on_detection([person(1, 200 + i * 30)], 1.0 + i * 0.1)
    assert g.registry.players[0].status != OUT


def test_button_press_picks_closest_and_ends_game():
    g = new_game()
    t = to_red(g, [person(1, 200, h=200), person(2, 600, h=400)])
    g.on_detection([person(1, 200, h=200), person(2, 600, h=400)], t + 0.1)
    winner = g.press_button(t + 0.2)
    assert winner.number == 2 and winner.status == FINISHED
    assert g.state == RESULT and g.winner is winner


def test_track_id_switch_reconnects():
    g = new_game()
    t = to_red(g, [person(1, 200)])
    g.on_detection([person(5, 205)], t + 0.1)  # 같은 자리, 새 ID
    pl = g.registry.players[0]
    assert pl.track_id == 5 and pl.visible


FRAME = (1280, 720)


def test_leaving_frame_at_edge_in_red_is_out():
    g = new_game()
    t = to_red(g, [person(1, 200), person(2, 1240)])      # 2번은 오른쪽 가장자리
    g.on_detection([person(1, 200), person(2, 1240)], t + 0.1, FRAME)
    for i in range(50):
        g.on_detection([person(1, 200)], t + 0.2 + i * 0.07, FRAME)
    assert g.registry.players[1].status == OUT
    assert g.registry.players[1].reason == "화면 이탈"


def test_disappearing_inside_frame_is_not_out():
    """화면 가운데서 안 잡히는 건(겹침·흔들림) 탈락시키지 않는다."""
    g = new_game()
    t = to_red(g, [person(1, 200), person(2, 600)])
    g.on_detection([person(1, 200), person(2, 600)], t + 0.1, FRAME)
    for i in range(50):
        g.on_detection([person(1, 200)], t + 0.2 + i * 0.07, FRAME)
    assert g.registry.players[1].status != OUT
    assert not g.registry.players[1].visible


def test_occluded_player_is_not_judged():
    """뒤에 선 사람이 앞사람에게 가려져 박스가 크게 바뀌어도 탈락하지 않는다."""
    g = new_game()
    front, back = person(1, 600, h=400), person(2, 640, h=300)
    t = to_red(g, [front, back])
    for i in range(40):
        now = t + 0.1 + i * 0.07
        hidden = person(2, 640 + (60 if now > t + 1.6 else 0), h=300)  # 가려진 채 박스가 흔들림
        g.on_detection([person(1, 600, h=400), hidden], now, FRAME)
    assert g.registry.players[1].status != OUT


def test_reappearing_player_gets_new_baseline():
    """잠깐 안 잡혔다가 다른 자세로 다시 잡혀도 그 순간 차이로 탈락하지 않는다."""
    g = new_game()
    t = to_red(g, [person(1, 200), person(2, 600)])
    for i in range(30):
        now = t + 0.1 + i * 0.07
        g.on_detection([person(1, 200), person(2, 600)], now, FRAME)
    for i in range(5):
        g.on_detection([person(1, 200)], t + 2.3 + i * 0.07, FRAME)
    for i in range(10):
        g.on_detection([person(1, 200), person(2, 600, dx=50)], t + 2.7 + i * 0.07, FRAME)
    assert g.registry.players[1].status != OUT


def walk_in_green(g, speed_px_per_s, frame=FRAME):
    """GREEN 동안 카메라 쪽으로 걸어오는 사람(박스 키가 커짐)."""
    g.to_lobby(0)
    g.on_detection([person(1, 600, h=200)], 0)
    g.start(0)
    g.update(1.0)
    assert g.state == GREEN
    for i in range(20):
        now = 1.0 + i * 0.07
        g.on_detection([person(1, 600, h=200 + speed_px_per_s * (now - 1.0))], now, frame)
        if g.state != GREEN:
            break


def test_rushing_triggers_early_stop():
    g = new_game(rules=Rules(3.0, 3.0, rush_speed=1.6))
    walk_in_green(g, 400)                   # 키 200px→ 초당 +400px: 아주 빠르게 달려옴
    assert g.state == RED and g.red_reason == "rush"
    assert any(e.kind == "turn" and e.reason == "rush" for e in g.pop_events())


def test_slow_walk_does_not_trigger_early_stop():
    g = new_game(rules=Rules(3.0, 3.0, rush_speed=1.6))
    walk_in_green(g, 30)                    # 천천히 다가옴
    assert g.state == GREEN
    assert 0 < g.rush_speed < 1.6


def test_rush_disabled_without_frame_size():
    g = new_game(rules=Rules(3.0, 3.0, rush_speed=1.6))
    walk_in_green(g, 400, frame=None)
    assert g.state == GREEN


def test_time_limit_ends_game():
    g = new_game(time_limit_s=5)
    to_red(g, [person(1, 200)])
    g.update(6.1)
    assert g.state == RESULT
    assert g.registry.players[0].reason == "시간 초과"


def test_all_out_ends_game():
    g = new_game()
    t = to_red(g, [person(1, 200)])
    for i in range(40):
        now = t + 0.1 + i * 0.07
        g.on_detection([person(1, 200, dx=60 if now > t + 1.6 else 0)], now)
    assert g.state == RESULT


def test_button_ignored_in_lobby():
    g = new_game()
    g.to_lobby(0)
    g.on_detection([person(1, 200)], 0)
    assert g.press_button(0.1) is None and g.state == LOBBY


def test_snap_back_catches_early_movers():
    g = new_game(rules=Rules(1.0, 1.0, snap_chance=1.0))
    t = to_red(g, [person(1, 200)])
    g.update(t + 1.0)                      # RED 끝 → GREEN (돌아섬)
    assert g.state == GREEN and g.snap_at is not None
    g.update(g.snap_at)                    # 곧바로 다시 돌아봄
    assert g.state == RED
    assert any(e.kind == "snap" for e in g.pop_events())


def test_fake_cuts_chant_short():
    g = new_game(rules=Rules(1.0, 1.0, fake_chance=1.0))
    t = to_red(g, [person(1, 200)])        # 첫 구호는 끊지 않음
    g.update(t + 1.0)
    assert g.state == GREEN and g.cut
    assert g.state_until - g.state_since < g.chant_full


def test_acceleration_drops_slow_speeds():
    cfg = FixedRulesConfig(chant_speeds=[0.7, 1.0, 1.5, 2.0], difficulty="easy")
    cfg._rules = Rules(accelerate=True)
    g = Game(cfg, prepare_chant=lambda s: 2.0, rng=random.Random(1))
    g.round = 10
    assert all(g._pick_speed() >= 1.5 for _ in range(50))


def test_presets_get_stricter():
    order = ["easy", "normal", "hard", "hell"]
    thr = [DIFFICULTIES[d]["judge"]["threshold"] for d in order]
    assert thr == sorted(thr, reverse=True)


def test_save_config_keeps_user_keys(tmp_path):
    import json
    from mugunghwa.config import load_config, save_config
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"device": "mps", "voice": "old"}), encoding="utf-8")
    cfg = load_config(p)
    cfg.voice, cfg.camera_index = "철수", 1
    save_config(cfg, p)
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["device"] == "mps" and data["voice"] == "철수" and data["camera_index"] == 1


def test_to_title_from_red_resets_everything():
    g = new_game()
    t = to_red(g, [person(1, 200), person(2, 600)])
    g.to_title(t + 0.5)
    assert g.state == "TITLE" and g.registry.players == [] and not g.registry.locked
    g.update(t + 10)                       # 처음 화면에서는 시간이 흘러도 게임이 진행되지 않음
    assert g.state == "TITLE" and g.pop_events() == []
    g.to_lobby(t + 11)                     # 다시 시작할 수 있음
    g.on_detection([person(1, 200)], t + 11)
    assert g.start(t + 11)


def test_grace_starts_after_stop_voice_ends():
    """판정 유예 = '멈춰!' 말소리 길이 + 난이도별 여유 (쉬움 0.5 / 보통 0.3 / 어려움·지옥 0초)."""
    expected = {"easy": 1100, "normal": 900, "hard": 600, "hell": 600}
    for diff, grace in expected.items():
        cfg = GameConfig(countdown_s=1, chant_speeds=[1.0], difficulty=diff)
        g = Game(cfg, prepare_chant=lambda s: 2.0, rng=random.Random(0), stop_voice_s=lambda: 0.6)
        g.to_lobby(0)
        g.on_detection([person(1, 200)], 0)
        g.start(0)
        g.update(1.0)
        g.update(g.state_until)            # GREEN 끝 → RED
        assert g.state == RED
        assert round(g.registry.params.grace_ms) == grace, diff
        assert g.registry.players[0].judge.params.grace_ms == g.registry.params.grace_ms


def test_threshold_tweak_survives_red_grace_update():
    """+/- 로 바꾼 임계값은 RED마다 유예를 다시 계산해도 유지된다."""
    from dataclasses import replace as dc_replace
    cfg = GameConfig(countdown_s=1, chant_speeds=[1.0], difficulty="normal")
    g = Game(cfg, prepare_chant=lambda s: 2.0, rng=random.Random(0), stop_voice_s=lambda: 0.6)
    g.to_lobby(0)
    g.on_detection([person(1, 200)], 0)
    g.start(0)
    g.registry.params = dc_replace(g.registry.params, threshold=0.05)
    g.update(1.0)
    g.update(g.state_until)
    assert g.registry.params.threshold == 0.05
