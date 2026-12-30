"""hypr/idle-lock: what counts as playing, and when it locks."""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True
path = str(Path(__file__).parent.parent / "hypr/idle-lock")
spec = importlib.util.spec_from_loader("idle_lock", importlib.machinery.SourceFileLoader("idle_lock", path))
il = importlib.util.module_from_spec(spec)
spec.loader.exec_module(il)


def node(state, cls='Stream/Output/Audio', app='mpv'):
    return {'type': 'PipeWire:Interface:Node', 'info': {'state': state, 'props': {'media.class': cls,
                                                                                  'application.name': app}}}


def test_streams_only_running_audio_outputs():
    dump = [node('running'), node('idle', app='paused'), node('running', 'Stream/Input/Audio', 'mic'),
            node('running', 'Audio/Sink', 'speakers'), {'type': 'PipeWire:Interface:Client', 'info': None}]
    assert il.running_streams(dump) == ['mpv']


def test_mpris_only_playing():
    assert il.mpris_playing('chromium.instance1 Stopped\nchromium.instance2 Playing\nspotify Paused\n') == [
        'chromium.instance2']
    assert il.mpris_playing('') == []


def run(monkeypatch, playing_seq, idle_s=100):
    clock = [0.0]
    calls = iter(playing_seq)
    locked = []
    monkeypatch.setattr(il, 'playing_now', lambda: next(calls))
    monkeypatch.setattr(il.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(il.time, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(il.subprocess, 'run', lambda cmd, check: locked.append(clock[0]))
    monkeypatch.setattr(il.sys, 'argv', ['idle-lock', str(idle_s)])
    il.main()
    return locked


def test_nothing_playing_locks_at_once(monkeypatch):
    assert run(monkeypatch, [[]]) == [0.0]


def test_after_playback_waits_a_full_idle_period(monkeypatch):
    # playing at 0 and 30 s, stopped from 60 s: locks once 100 s passed without playback, at the next poll
    assert run(monkeypatch, [['mpv'], ['mpv']] + [[]] * 10) == [180.0]


def test_playback_resuming_restarts_the_wait(monkeypatch):
    assert run(monkeypatch, [['mpv'], [], [], ['mpv']] + [[]] * 10) == [240.0]
