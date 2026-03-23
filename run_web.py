from app import create_app

# Entry point do serviço WEB (UI/Admin).
app = create_app(mode="web")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
