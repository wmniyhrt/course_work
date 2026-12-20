from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.models import AuditLog, Booking, Studio, User
from app.security import log_security_event, role_required

admin_bp = Blueprint("admin", __name__)


@admin_bp.route("/staff")
@login_required
@role_required("staff", "admin")
def staff_panel():
    status_filter = request.args.get("status", "pending")
    query = Booking.query
    if status_filter and status_filter != "all":
        query = query.filter_by(status=status_filter)

    bookings = query.order_by(Booking.start_time.desc()).limit(100).all()
    studios = Studio.query.order_by(Studio.id).all()
    return render_template(
        "staff_panel.html",
        bookings=bookings,
        studios=studios,
        status_filter=status_filter,
    )


@admin_bp.route("/staff/bookings/<int:booking_id>/status", methods=["POST"])
@login_required
@role_required("staff", "admin")
def update_booking_status(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    new_status = request.form.get("status")
    if new_status not in ("pending", "confirmed", "completed", "cancelled"):
        flash("Недопустимый статус.", "danger")
        return redirect(url_for("admin.staff_panel"))

    old_status = booking.status
    allowed = {"pending": {"pending", "confirmed", "cancelled"}, "confirmed": {"confirmed", "completed", "cancelled"}, "completed": {"completed"}, "cancelled": {"cancelled"}}
    if new_status not in allowed.get(old_status, set()):
        flash("Недопустимый переход статуса заявки.", "warning")
        return redirect(url_for("admin.staff_panel"))
    booking.status = new_status
    db.session.commit()
    log_security_event(
        event_type="BOOKING_STATUS_CHANGED",
        details=f"Статус брони #{booking_id} изменен: {old_status} -> {new_status}",
        severity="INFO",
        user_id=current_user.id,
    )
    flash(f"Статус бронирования #{booking_id} изменен на '{new_status}'.", "success")
    return redirect(url_for("admin.staff_panel"))


@admin_bp.route("/admin")
@login_required
@role_required("admin")
def admin_panel():
    severity_filter = request.args.get("severity", "ALL")
    log_query = AuditLog.query
    if severity_filter != "ALL":
        log_query = log_query.filter_by(severity=severity_filter)

    logs = log_query.order_by(AuditLog.created_at.desc()).limit(100).all()
    users = User.query.order_by(User.id.asc()).limit(100).all()
    stats = {
        "total_users": User.query.count(),
        "total_bookings": Booking.query.count(),
        "total_logs": AuditLog.query.count(),
        "warnings": AuditLog.query.filter(AuditLog.severity.in_(["WARNING", "CRITICAL"])).count(),
    }
    return render_template(
        "admin_panel.html",
        logs=logs,
        users=users,
        stats=stats,
        severity_filter=severity_filter,
    )


@admin_bp.route("/admin/users/<int:user_id>/role", methods=["POST"])
@login_required
@role_required("admin")
def change_user_role(user_id):
    user = User.query.get_or_404(user_id)
    new_role = request.form.get("role")
    if new_role not in ("client", "staff", "admin"):
        flash("Недопустимая роль.", "danger")
        return redirect(url_for("admin.admin_panel"))

    if user.id == current_user.id and new_role != "admin":
        flash("Нельзя лишить себя роли администратора.", "warning")
        return redirect(url_for("admin.admin_panel"))
    old_role = user.role
    user.role = new_role
    db.session.commit()
    log_security_event(
        event_type="USER_ROLE_CHANGED",
        details=f"Роль пользователя {user.username} изменена: {old_role} -> {new_role}",
        severity="WARNING",
        user_id=current_user.id,
    )
    flash(f"Роль пользователя {user.username} обновлена на '{new_role}'.", "success")
    return redirect(url_for("admin.admin_panel"))


@admin_bp.route('/admin/analytics/export')
@login_required
@role_required('admin')
def export_analytics():
    from flask import Response
    from app.analytics import bookings_csv
    data = bookings_csv()
    log_security_event('ANALYTICS_EXPORTED', 'Выгружены агрегированные показатели без ПДн', 'INFO', current_user.id)
    return Response(data, mimetype='text/csv', headers={
        'Content-Disposition': 'attachment; filename=photostudio_datalens.csv',
        'Cache-Control': 'no-store',
    })
