"""Entry point: run with `flask run` or `python app.py`."""
from juggle import create_app

app = create_app()

if __name__ == "__main__":
    app.run()
