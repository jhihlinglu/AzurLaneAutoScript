import os

from module.config.config import TaskEnd
from module.event.base import STAGE_FILTER, EventBase, EventStage
from module.exception import ScriptEnd, RequestHumanTakeover
from module.logger import logger


class EventClear(EventBase):
    def run(self, *args, **kwargs):
        # Align Campaign_Event so convert_stages uses the correct folder for stage name mapping
        self.config.override(Campaign_Event=self.config.EventClear_Event)
        # Filter map files
        stages = [EventStage(file) for file in os.listdir(f'./campaign/{self.config.EventClear_Event}')]
        stages = self.convert_stages(stages)
        logger.attr('Stage', [str(stage) for stage in stages])
        logger.attr('StageFilter', self.config.EventClear_StageFilter)
        STAGE_FILTER.load(self.config.EventClear_StageFilter)
        self.convert_stages(STAGE_FILTER)
        stages = [str(stage) for stage in STAGE_FILTER.apply(stages)]
        logger.attr('Filter sort', ' > '.join(stages))

        if not stages:
            logger.warning('No stage satisfy current filter')
            self.config.Scheduler_Enable = False
            self.config.task_stop()

        # Resume from last cleared stage
        logger.info(f'LastStage: {self.config.EventClear_LastStage}')
        last = str(self.config.EventClear_LastStage).lower()
        last = self.convert_stages(last)
        if last in stages:
            stages = stages[stages.index(last) + 1:]
            logger.attr('Remaining stages', ' > '.join(stages))
        else:
            logger.info('Start from the beginning')

        if not stages:
            logger.info('All stages have been cleared, disabling task')
            self.config.Scheduler_Enable = False
            self.config.task_stop()

        for stage in stages:
            stage = str(stage)
            self.config.override(
                Campaign_Mode=self.config.EventClear_Mode,
                StopCondition_MapAchievement=self.config.EventClear_MapAchievement,
                StopCondition_RunCount=0,
                StopCondition_StageIncrease=False,
            )
            task_ended_early = False
            try:
                super().run(name=stage, folder=self.config.EventClear_Event, total=0)
            except TaskEnd:
                # task_switched() or event_time_limit inside CampaignRun
                task_ended_early = True
            except ScriptEnd as e:
                if str(e) == 'Campaign name error':
                    task = self.config.task.command
                    logger.critical(
                        f'Cannot find stage "{stage}". '
                        f'Stage "{stage}" may not be unlocked yet. '
                        f'Use task "Event" to unlock it before using task "{task}"')
                    raise RequestHumanTakeover
                # Other ScriptEnd (e.g. StopCondition_MapAchievement reached) means
                # this stage ended normally. Fall through to the stage_cleared check
                # below instead of aborting the whole EventClear run.

            if task_ended_early:
                # Save LastStage if any battles completed so we resume correctly
                if self.run_count > 0:
                    with self.config.multi_set():
                        self.config.Scheduler_Enable = True
                        self.config.EventClear_LastStage = stage
                self.config.task_stop()

            # Reliable achievement signal: handle_map_stop() sets Scheduler_Enable=False
            # when triggered_map_stop() fires (stage truly achieved).
            # Emotion control keeps Enable=True (emotion handler re-enables before stopping).
            # NOTE: self.campaign.config is a deepcopy of self.config, made fresh per stage
            # in CampaignRun.load_campaign() (module/campaign/run.py). Mutations made deep
            # inside the campaign (like handle_map_stop()) land on that copy and never sync
            # back to self.config, so this must be read from self.campaign.config.
            stage_cleared = not self.campaign.config.Scheduler_Enable

            if not stage_cleared:
                # Stopped before achievement was confirmed (emotion control, oil stop, etc.)
                # Config NextRun/Enable already set by whichever handler stopped us.
                # Add oil delay on top if oil is also low.
                if self.get_oil() < max(500, self.config.StopCondition_OilLimit):
                    with self.config.multi_set():
                        self.config.task_delay(minute=(120, 240))
                self.config.task_stop()

            # Stage cleared — oil check before advancing
            if self.get_oil() < max(500, self.config.StopCondition_OilLimit):
                with self.config.multi_set():
                    self.config.Scheduler_Enable = True
                    self.config.EventClear_LastStage = stage
                    self.config.task_delay(minute=(120, 240))
                self.config.task_stop()

            if self.run_count == 0:
                logger.info(f'Stage {stage} already achieved, advancing')

            # Re-enable and record progress. Do NOT call task_delay(minute=0) here —
            # that would change NextRun and make task_switched() always return True,
            # breaking the loop after every stage. Let the loop continue naturally;
            # task_switched() will interrupt only when another task actually takes priority.
            with self.config.multi_set():
                self.config.Scheduler_Enable = True
                self.config.EventClear_LastStage = stage

            if self.config.task_switched():
                self.config.task_stop()

        logger.hr('All stages cleared')
        self.config.Scheduler_Enable = False
        self.config.task_stop()
