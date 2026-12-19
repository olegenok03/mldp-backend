class AccountNotFoundError(Exception):
    """Вызывается, если аккаунта с таким account_id не существует."""


class ItemNotFoundError(Exception):
    """Вызывается, если объявления с таким item_id не существует."""
