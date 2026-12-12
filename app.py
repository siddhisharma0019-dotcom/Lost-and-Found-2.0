import os
import secrets
from datetime import datetime
from io import BytesIO

import qrcode
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "change-this-secret-key-for-your-project")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///lost_found.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)


class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    category = db.Column(db.String(60), nullable=False)
    description = db.Column(db.String(300), nullable=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    status = db.Column(db.String(30), default="Registered", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    owner = db.relationship("User", backref="items")


class FoundReport(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(db.Integer, db.ForeignKey("item.id"), nullable=False)
    finder_name = db.Column(db.String(80), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    found_location = db.Column(db.String(150), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    item = db.relationship("Item", backref="reports")


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.context_processor
def inject_year():
    return {"current_year": datetime.now().year}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 6:
            flash("Enter your name, a valid email and a password of at least 6 characters.", "error")
            return redirect(url_for("register"))
        if User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "error")
            return redirect(url_for("register"))
        user = User(name=name, email=email, password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        login_user(user)
        flash("Your account has been created. Welcome!", "success")
        return redirect(url_for("dashboard"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            flash("You are now logged in.", "success")
            return redirect(url_for("dashboard"))
        flash("Email or password is incorrect.", "error")
    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    items = Item.query.filter_by(owner_id=current_user.id).order_by(Item.created_at.desc()).all()
    reports = (FoundReport.query.join(Item)
               .filter(Item.owner_id == current_user.id)
               .order_by(FoundReport.created_at.desc()).all())
    return render_template("dashboard.html", items=items, reports=reports)


@app.route("/add-item", methods=["GET", "POST"])
@login_required
def add_item():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        if not name or not category:
            flash("Please enter the item name and category.", "error")
            return redirect(url_for("add_item"))
        item = Item(
            token=secrets.token_urlsafe(18),
            name=name,
            category=category,
            description=description,
            owner_id=current_user.id
        )
        db.session.add(item)
        db.session.commit()
        flash("Item registered! Download its QR code and attach it to the item.", "success")
        return redirect(url_for("dashboard"))
    return render_template("add_item.html")


@app.route("/item/<token>")
def public_item(token):
    item = Item.query.filter_by(token=token).first_or_404()
    return render_template("public_item.html", item=item)


@app.route("/qr/<token>.png")
@login_required
def qr_code(token):
    item = Item.query.filter_by(token=token, owner_id=current_user.id).first_or_404()
    link = url_for("public_item", token=item.token, _external=True)
    image = qrcode.make(link)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png", download_name=f"{item.name.replace(' ', '_')}_QR.png")


@app.route("/found/<token>", methods=["POST"])
def report_found(token):
    item = Item.query.filter_by(token=token).first_or_404()
    finder_name = request.form.get("finder_name", "").strip()
    message = request.form.get("message", "").strip()
    location = request.form.get("found_location", "").strip()
    if not finder_name or not message:
        flash("Please enter your name and a short message.", "error")
        return redirect(url_for("public_item", token=token))
    report = FoundReport(item_id=item.id, finder_name=finder_name, message=message, found_location=location)
    item.status = "Found - owner notified"
    db.session.add(report)
    db.session.commit()
    flash("Thank you! The owner can now see your message in their dashboard.", "success")
    return redirect(url_for("public_item", token=token))


@app.route("/mark-returned/<int:item_id>", methods=["POST"])
@login_required
def mark_returned(item_id):
    item = Item.query.filter_by(id=item_id, owner_id=current_user.id).first_or_404()
    item.status = "Returned"
    db.session.commit()
    flash("Item marked as returned.", "success")
    return redirect(url_for("dashboard"))


with app.app_context():
    db.create_all()


if __name__ == "__main__":
    app.run(debug=True)
