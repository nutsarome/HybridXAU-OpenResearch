"""python -m src.main [serve|train|promote|download|audit]"""

import argparse
from src.base import Settings, initialize, DATA
from src.ml.market import historical, aggregate, Terminal
from src.research.train import promote, train


def download():
    import httpx

    DATA.mkdir(parents=True, exist_ok=True)
    for name, source in [
        (
            "XAUUSD_M15.parquet",
            "Yllvar/fx-historical-data/resolve/main/XAUUSD/XAUUSD_M15.parquet",
        ),
        (
            "events.csv",
            "vichetkao/xauusd_dataset_2026/resolve/main/data/events/high_impact_events.csv",
        ),
    ]:
        path = DATA / name
        if not path.exists():
            r = httpx.get(
                "https://huggingface.co/datasets/" + source,
                follow_redirects=True,
                timeout=90,
            )
            r.raise_for_status()
            temp = path.with_suffix(".tmp")
            temp.write_bytes(r.content)
            temp.replace(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument(
        "command",
        choices=["serve", "train", "promote", "download", "audit", "export"],
        default="serve",
        nargs="?",
    )
    p.add_argument("--model")
    p.add_argument("--mode", choices=["replay", "demo"])
    args = p.parse_args()
    cfg = Settings(**({"mode": args.mode} if args.mode else {}))
    if args.command == "download":
        return download()
    initialize(cfg)
    if args.command == "export":
        from src.ml.export import export

        return export(cfg, args.model)
    if args.command == "promote":
        return promote(cfg, args.model)
    if args.command == "audit":
        from src.research.audit import audit

        return audit(cfg)
    if args.command == "train":
        data = (
            aggregate(historical().tail(50000))
            if cfg.mode == "replay"
            else Terminal(cfg).bars(True)
        )
        print(train(cfg, data))
    if args.command == "serve":
        import uvicorn
        from src.api.server import create_app

        uvicorn.run(
            create_app(cfg),
            host="127.0.0.1",
            port=cfg.port,
            access_log=False,
            workers=1,
        )


if __name__ == "__main__":
    main()
