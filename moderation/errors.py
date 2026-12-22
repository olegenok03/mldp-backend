class AccountNotFoundError(Exception):
    """Вызывается, если аккаунта с таким account_id не существует."""


class ItemNotFoundError(Exception):
    """Вызывается, если объявления с таким item_id не существует."""


class ModerationResultNotFoundError(Exception):
    """Вызывается, если события с таким task_id не существует."""


class TemporaryModerationError(Exception):
    """Временная ошибка модерации (недоступна БД, таймаут): имеет смысл повторить."""


class PermanentModerationError(Exception):
    """Постоянная ошибка модерации (удалённое объявление, невалидное сообщение): повторы не помогут."""
