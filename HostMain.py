"""
HostMain.py — точка входа хост-бота.

Архитектура:
 - Один процесс, один asyncio event loop
 - Один shared asyncpg pool (HostDatabase.pool)
 - Хост-бот: отдельный Dispatcher
 - Все магазины: ОДИН shop_dp с UnifiedShopMiddleware (через ShopManager)
 - При создании нового магазина добавляется новый polling-task
"""

import os
import sys
import asyncio
import logging
from antispam import AntiSpamMiddleware

# Загружаем .env ДО импорта конфигов
_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env_path):
    with open(_env_path) as _f:
        for _line in _f:
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _key, _, _val = _line.partition("=")
                os.environ.setdefault(_key.strip(), _val.strip())

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

import HostDatabase
import ShopManager
from HostConfig import HOST_TOKEN, ADMINS
from HostHandlers import HostRouter
from SpamWorker import spam_worker
from ShopManager import (
    UnifiedShopMiddleware,
    start_shop_bot,
    stop_shop_bot,
    _shop_tasks,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

logger = logging.getLogger(__name__)


def validate_config():
    errors = []
    if not HOST_TOKEN:
        errors.append("HOST_TOKEN не задан")
    elif ":" not in HOST_TOKEN or len(HOST_TOKEN) < 20:
        errors.append(f"HOST_TOKEN выглядит неверно: '{HOST_TOKEN[:30]}'")
    if not os.getenv("DB_NAME", ""):
        errors.append("DB_NAME не задан")
    if not os.getenv("DB_PASSWORD", ""):
        errors.append("DB_PASSWORD не задан")
    if not ADMINS:
        errors.append("ADMINS пустой — задайте ADMINS=ваш_telegram_id в .env")
    if errors:
        print("\n" + "=" * 60)
        print("🚫 ОШИБКА КОНФИГУРАЦИИ — бот не может запуститься!\n")
        for e in errors:
            print(f"  ❌ {e}")
        print("\n💡 Запустите: python setup.py")
        print("   Или создайте .env по образцу .env.example")
        print("=" * 60 + "\n")
        sys.exit(1)


async def start_existing_shops():
    """При запуске поднимаем все сохранённые магазины."""
    rows = await HostDatabase.pool.fetch(
        "SELECT bot_token, owner_id, schema_name FROM shops")
    for shop in rows:
        await start_shop_bot(
            token=shop["bot_token"],
            owner_id=shop["owner_id"],
            schema=shop["schema_name"])
    logger.info(f"Поднято магазинов: {len(rows)}")


async def main():
    validate_config()

    try:
        await HostDatabase.create_pool()
    except Exception as e:
        print("\n" + "=" * 60)
        print(f"🚫 Не удалось подключиться к PostgreSQL:\n   {e}\n")
        print("💡 Проверьте PostgreSQL и параметры в .env")
        print("=" * 60 + "\n")
        sys.exit(1)

    # Обновляем список ADMINS из БД при старте
    from HostConfig import ADMINS as _admins
    db_admins = await HostDatabase.get_all_admins()
    for a in db_admins:
        if a not in _admins:
            _admins.append(a)

    # ─── Хост-бот ───
    try:
        host_bot = Bot(token=HOST_TOKEN)
    except Exception as e:
        print(f"\n🚫 Неверный токен бота: {e}\n")
        sys.exit(1)

    host_dp = Dispatcher(storage=MemoryStorage())
    host_dp.message.middleware(AntiSpamMiddleware(delay=1))
    host_dp.callback_query.middleware(AntiSpamMiddleware(delay=1))
    host_dp.include_router(HostRouter)

    # ─── Shop Dispatcher (один на все магазины) ───
    from SHOP.handlers import router as shop_router
    ShopManager.shop_dp = Dispatcher(storage=MemoryStorage())
    ShopManager.shop_dp.message.middleware(AntiSpamMiddleware(delay=1))
    ShopManager.shop_dp.callback_query.middleware(AntiSpamMiddleware(delay=1))
    ShopManager.shop_dp.update.outer_middleware(UnifiedShopMiddleware())
    ShopManager.shop_dp.include_router(shop_router)

    # Запускаем существующие магазины
    asyncio.create_task(start_existing_shops())
    asyncio.create_task(spam_worker())

    logger.info(f"Хост-бот запущен. Admins: {ADMINS}")

    try:
        await host_dp.start_polling(host_bot, handle_signals=True)
    finally:
        # Останавливаем все shop-задачи
        for task in list(_shop_tasks.values()):
            task.cancel()
        if _shop_tasks:
            await asyncio.gather(*_shop_tasks.values(), return_exceptions=True)
        await host_bot.session.close()
        logger.info("Закрываем пул базы данных...")
        await HostDatabase.close_pool()


if __name__ == "__main__":
    asyncio.run(main())
