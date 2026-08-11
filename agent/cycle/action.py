"""Custom Maa actions used only by the cycle-stamina task."""

from __future__ import annotations

import random
import re
import time
from typing import Any

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from agent.common.ad import screenshot_without_ad
from agent.cycle import state
from agent.stamina.utils import parse_multiplier


MULTIPLIER_POINT = (427, 1133)
CLICK_DELAY_RANGE = (1.0, 1.5)
OCR_RETRY_COUNT = 3
MAX_DISCOVERY_CLICKS = 10
MAX_RESTORE_CLICKS = 10
LOW_STAMINA_THRESHOLD = 10
ACTIVITY_CLAIM_POINT = (350, 995)
CLAIM_SAFETY_CLICKS = 1
FRACTION_PATTERN = re.compile(r"(\d+)\s*[/／]\s*(\d+)")


def _log(message: str) -> None:
    print(f"[Cycle] {message}", flush=True)


def _is_stopping(context: Context) -> bool:
    return context.tasker.stopping or not context.tasker.running


def _state_label(current: state.CycleState) -> str:
    server = current.current_server or "<complete>"
    return f"[{current.current_index + 1}/{len(current.servers)}] server={server}"


def _action_param(argv: CustomAction.RunArg) -> Any:
    return getattr(argv, "custom_action_param", None)


def _read_fraction(context: Context, node_name: str) -> tuple[int, int] | None:
    """Read an isolated Cycle OCR node containing a current/target value."""

    detail = context.run_recognition(node_name, screenshot_without_ad(context))
    if detail is None:
        return None
    results = detail.filtered_results or detail.all_results or []
    for result in results:
        text = str(getattr(result, "text", "")).replace("O", "0").replace("〇", "0")
        match = FRACTION_PATTERN.search(text)
        if match is None:
            continue
        current, target = (int(value) for value in match.groups())
        if target > 0:
            return current, target
    return None


@AgentServer.custom_action("cycle_initialize")
class CycleInitialize(CustomAction):
    """Parse the configured server list and create fresh task-local state."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            current, duplicates = state.initialize(context, _action_param(argv))
            _log(f"initialized servers={len(current.servers)}")
            for duplicate in duplicates:
                _log(f"duplicate server ignored: {duplicate}")
            return True
        except Exception as error:
            _log(f"phase=parse result=error reason={error}")
            return False


@AgentServer.custom_action("cycle_prepare_server")
class CyclePrepareServer(CustomAction):
    """Inject the current server name into the isolated Cycle OCR nodes."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            if _is_stopping(context):
                return False
            current = state.get(context)
            if current.complete:
                context.override_next(argv.node_name, "CycleAllComplete")
                return True

            current.phase = "select"
            current.retry_count = 0
            current.reward_low_seen = False
            server = current.current_server
            assert server is not None
            context.override_pipeline(
                {
                    "CycleCurrentServerMatches": {
                        "recognition": {"param": {"expected": [server]}}
                    },
                    "CycleSelectServer": {
                        "recognition": {"param": {"expected": [server]}}
                    },
                }
            )
            _log(f"{_state_label(current)} phase=select result=prepare")
            return True
        except Exception as error:
            _log(f"phase=prepare result=error reason={error}")
            return False


@AgentServer.custom_action("cycle_server_complete")
class CycleServerComplete(CustomAction):
    """Advance once after the isolated stamina or advertising route finishes."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            if _is_stopping(context):
                return False
            current = state.get(context)
            _log(f"{_state_label(current)} phase=complete result=done")
            current.current_index += 1
            current.retry_count = 0
            current.phase = "complete"
            context.override_next(
                argv.node_name,
                "CycleAllComplete" if current.complete else "CycleOpenMainMenu",
            )
            return True
        except Exception as error:
            _log(f"phase=complete result=error reason={error}")
            return False


@AgentServer.custom_action("cycle_all_complete")
class CycleAllComplete(CustomAction):
    """Emit a final summary and release the per-task state."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            current = state.get(context)
            _log(f"completed servers={len(current.servers)}/{len(current.servers)}")
        except Exception:
            _log("completed")
        finally:
            state.clear(context)
        return True


@AgentServer.custom_action("cycle_sticker_wheel_detected")
class CycleStickerWheelDetected(CustomAction):
    """Log the isolated sticker-wheel route before collecting its rewards."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            current = state.get(context)
            current.phase = "sticker"
            _log(f"{_state_label(current)} phase=sticker result=quick-collect")
            return True
        except Exception as error:
            _log(f"phase=sticker result=error reason={error}")
            return False


@AgentServer.custom_action("cycle_reward_check")
class CycleRewardCheck(CustomAction):
    """Open the activity once when stamina crosses into the low range."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            if _is_stopping(context):
                return False
            current = state.get(context)
            stamina = _read_fraction(context, "CycleRewardStaminaOCR")
            if stamina is None:
                return True

            remaining, maximum = stamina
            if remaining > LOW_STAMINA_THRESHOLD:
                current.reward_low_seen = False
                return True
            if current.reward_low_seen:
                return True

            current.reward_low_seen = True
            current.phase = "reward"
            context.override_next(argv.node_name, "CycleRewardOpenActivity")
            _log(
                f"{_state_label(current)} phase=reward "
                f"result=trigger stamina={remaining}/{maximum}"
            )
            return True
        except Exception as error:
            _log(f"phase=reward result=check-error reason={error}")
            return True


@AgentServer.custom_action("cycle_reward_claim")
class CycleRewardClaim(CustomAction):
    """Claim milestones and route based on whether a reward click succeeded."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            if _is_stopping(context):
                return False
            current = state.get(context)
            progress = _read_fraction(context, "CycleRewardProgressOCR")
            if progress is None:
                _log(f"{_state_label(current)} phase=reward result=progress-unreadable")
                context.override_next(argv.node_name, "CycleRewardReturnNoClaim")
                return True

            value, step = progress
            claims = value // step
            if claims == 0:
                _log(
                    f"{_state_label(current)} phase=reward "
                    f"result=no-claim progress={value}/{step}"
                )
                context.override_next(argv.node_name, "CycleRewardReturnNoClaim")
                return True

            clicks = claims + CLAIM_SAFETY_CLICKS
            _log(
                f"{_state_label(current)} phase=reward "
                f"result=claim progress={value}/{step} clicks={clicks}"
            )
            claimed = False
            for _ in range(clicks):
                if _is_stopping(context):
                    return False
                job = context.tasker.controller.post_click(*ACTIVITY_CLAIM_POINT).wait()
                if not job.succeeded:
                    _log(f"{_state_label(current)} phase=reward result=claim-click-failed")
                    break
                claimed = True
                time.sleep(0.6)
            context.override_next(
                argv.node_name,
                "CycleRewardReturnAfterClaim" if claimed else "CycleRewardReturnNoClaim",
            )
            return True
        except Exception as error:
            _log(f"phase=reward result=claim-error reason={error}")
            context.override_next(argv.node_name, "CycleRewardReturnNoClaim")
            return True


def _read_multiplier(context: Context) -> int | None:
    for _ in range(OCR_RETRY_COUNT):
        if _is_stopping(context):
            return None
        detail = context.run_recognition("CycleStaminaMultipleOCR", screenshot_without_ad(context))
        if detail is not None:
            results = detail.filtered_results or detail.all_results or []
            for result in results:
                value = parse_multiplier(str(getattr(result, "text", "")).strip())
                if value is not None:
                    return value
        time.sleep(0.2)
    return None


def _click_multiplier(context: Context) -> bool:
    job = context.tasker.controller.post_click(*MULTIPLIER_POINT).wait()
    if not job.succeeded:
        return False
    time.sleep(random.uniform(*CLICK_DELAY_RANGE))
    return True


@AgentServer.custom_action("cycle_set_max_stamina_multiple")
class CycleSetMaxStaminaMultiple(CustomAction):
    """Use Cycle OCR nodes to set the maximum currently available multiplier."""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            current = state.get(context)
            current.phase = "stamina"
            _log(f"{_state_label(current)} phase=stamina result=starting")
            value = _read_multiplier(context)
            if value is None:
                raise RuntimeError("unable to read initial multiplier")
            observed = {value}

            for _ in range(MAX_DISCOVERY_CLICKS):
                if _is_stopping(context) or not _click_multiplier(context):
                    return False
                next_value = _read_multiplier(context)
                if next_value is None:
                    raise RuntimeError("unable to read multiplier after click")
                if next_value == value:
                    _log(f"{_state_label(current)} phase=stamina result=multiplier-{value}")
                    return True
                if next_value < value:
                    maximum = max(observed)
                    for _ in range(MAX_RESTORE_CLICKS):
                        if next_value == maximum:
                            _log(f"{_state_label(current)} phase=stamina result=multiplier-{maximum}")
                            return True
                        if not _click_multiplier(context):
                            return False
                        next_value = _read_multiplier(context)
                        if next_value is None:
                            return False
                    return next_value == maximum
                observed.add(next_value)
                value = next_value
            raise RuntimeError(f"multiplier cycle was not found: {sorted(observed)}")
        except Exception as error:
            _log(f"phase=stamina result=multiplier-error reason={error}")
            return False
