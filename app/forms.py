from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, EqualTo, Length, NumberRange, Optional, ValidationError


def bcrypt_length(form, field):
    if field.data and len(field.data.encode('utf-8')) > 72:
        raise ValidationError('Пароль должен занимать не более 72 байт в UTF-8.')


class RegisterForm(FlaskForm):
    username = StringField("Логин", validators=[DataRequired(), Length(min=3, max=64)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    full_name = StringField("ФИО", validators=[DataRequired(), Length(min=2, max=120)])
    phone = StringField("Телефон (будет зашифрован в БД)", validators=[Optional(), Length(max=30)])
    passport = StringField("Серия и номер паспорта (для договора, шифруется)", validators=[Optional(), Length(max=30)])
    password = PasswordField("Пароль", validators=[DataRequired(), Length(min=8, max=64), bcrypt_length])
    confirm_password = PasswordField("Повтор пароля", validators=[DataRequired(), EqualTo("password", message="Пароли не совпадают")])
    submit = SubmitField("Зарегистрироваться")


class LoginForm(FlaskForm):
    username = StringField("Логин", validators=[DataRequired()])
    password = PasswordField("Пароль", validators=[DataRequired(), bcrypt_length])
    submit = SubmitField("Войти")


class ProfileForm(FlaskForm):
    full_name = StringField("ФИО", validators=[DataRequired(), Length(min=2, max=120)])
    phone = StringField("Телефон", validators=[Optional(), Length(max=30)])
    passport = StringField("Паспортные данные", validators=[Optional(), Length(max=30)])
    submit = SubmitField("Сохранить изменения")


class BookingForm(FlaskForm):
    booking_date = DateField("Дата съемки", validators=[DataRequired()], format="%Y-%m-%d")
    start_hour = SelectField(
        "Время начала",
        coerce=int,
        choices=[(h, f"{h:02d}:00") for h in range(8, 22)],
        validators=[DataRequired()],
    )
    duration_hours = IntegerField(
        "Длительность (часов)",
        validators=[DataRequired(), NumberRange(min=1, max=12)],
        default=2,
    )
    needs_makeup_room = BooleanField("Арендовать гримерную (+500 руб.)")
    equipment_id = SelectField("Доп. оборудование", coerce=int, validators=[Optional()])
    equipment_qty = IntegerField("Кол-во оборудования", validators=[Optional(), NumberRange(min=1, max=10)], default=1)
    notes = TextAreaField("Пожелания к съемке", validators=[Optional(), Length(max=300)])
    submit = SubmitField("Забронировать зал")
