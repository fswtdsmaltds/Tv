#!/usr/bin/env python3
import sys, os
bot_dir = os.path.join(os.path.dirname(__file__), "telegram_bot")
sys.path.insert(0, bot_dir)
os.chdir(bot_dir)
import run

if __name__ == "__main__":
    run.main()
