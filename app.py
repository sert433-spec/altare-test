from flask import Flask

app = Flask(__name__)

@app.route("/")
def home():
    return "<h1>Meri website chal rahi hai!</h1>"
