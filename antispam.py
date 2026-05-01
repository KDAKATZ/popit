from aiogram import BaseMiddleware
import time

class AntiSpamMiddleware(BaseMiddleware):
    def __init__(self, delay=1):
        self.delay = delay
        self.users = {}

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)

        # если вдруг нет пользователя (редко, но бывает)
        if not user:
            return await handler(event, data)

        user_id = user.id
        now = time.time()

        last_time = self.users.get(user_id)

        # если спамит — просто игнорим
        if last_time and (now - last_time < self.delay):
            return

        # обновляем время
        self.users[user_id] = now

        return await handler(event, data)