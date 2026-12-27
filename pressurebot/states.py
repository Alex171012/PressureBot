from aiogram.fsm.state import State, StatesGroup


class MeasurementForm(StatesGroup):
    manual = State()
    edit = State()


class ReminderForm(StatesGroup):
    add = State()
