from flask import Blueprint,render_template
from models import FAQ,Manual


def register_support(app):
    bp=Blueprint("enterprise_support",__name__)
    @bp.get("/soporte")
    def support():
        return render_template("public/enterprise-support.html",faqs=FAQ.query.filter_by(is_active=True).order_by(FAQ.position,FAQ.id).limit(8).all(),
            manuals=Manual.query.filter_by(is_active=True,status="publicado",deleted_at=None).order_by(Manual.updated_at.desc()).limit(6).all(),page_title="Centro de soporte técnico | AFCyber Solutions")
    app.register_blueprint(bp)
