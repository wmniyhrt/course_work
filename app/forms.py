from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    DecimalField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import (
    DataRequired,
    Email,
    EqualTo,
    Length,
    NumberRange,
    Optional,
    Regexp,
    ValidationError,
)


PHONE_REGEX = r"^[+\d][\d\s\-\(\)]{6,24}$"
PASSPORT_REGEX = r"^[\d\s\-]{4,20}$"
USERNAME_REGEX = r"^[A-Za-z0-9_.\-]{3,64}$"


def bcrypt_length(form, field):
    if field.data and len(field.data.encode("utf-8")) > 72:
        raise ValidationError("Пароль должен занимать не более 72 байт в UTF-8.")


class RegisterForm(FlaskForm):
    username = StringField(
        "Логин",
        validators=[
            DataRequired(message="Укажите логин."),
            Length(min=3, max=64),
            Regexp(USERNAME_REGEX, message="Логин может содержать только латиницу, цифры и символы _ . -"),
        ],
    )
    email = StringField("Email", validators=[DataRequired(message="Укажите email."), Email(message="Некорректный email."), Length(max=120)])
    full_name = StringField("ФИО", validators=[DataRequired(message="Укажите ФИО."), Length(min=2, max=120)])
    phone = StringField(
        "Телефон (шифруется в БД)",
        validators=[Optional(), Regexp(PHONE_REGEX, message="Введите корректный номер телефона (только цифры, +, -, скобки).")],
    )
    passport = StringField(
        "Серия и номер паспорта (для договора, шифруется)",
        validators=[Optional(), Regexp(PASSPORT_REGEX, message="Введите только цифры серии и номера паспорта.")],
    )
    password = PasswordField(
        "Пароль",
        validators=[DataRequired(message="Укажите пароль."), Length(min=8, max=64, message="Минимум 8 символов."), bcrypt_length],
    )
    confirm_password = PasswordField(
        "Повтор пароля",
        validators=[DataRequired(), EqualTo("password", message="Пароли не совпадают.")],
    )
    submit = SubmitField("Создать аккаунт")


class LoginForm(FlaskForm):
    username = StringField("Логин", validators=[DataRequired(message="Введите логин.")])
    password = PasswordField("Пароль", validators=[DataRequired(message="Введите пароль."), bcrypt_length])
    submit = SubmitField("Войти")


class ProfileForm(FlaskForm):
    full_name = StringField("ФИО", validators=[DataRequired(), Length(min=2, max=120)])
    phone = StringField(
        "Телефон",
        validators=[Optional(), Regexp(PHONE_REGEX, message="Некорректный формат телефона.")],
    )
    passport = StringField(
        "Паспортные данные",
        validators=[Optional(), Regexp(PASSPORT_REGEX, message="Допустимы только цифры и пробелы.")],
    )
    submit = SubmitField("Сохранить изменения")


class ChangePasswordForm(FlaskForm):
    current_password = PasswordField("Текущий пароль", validators=[DataRequired(), bcrypt_length])
    new_password = PasswordField(
        "Новый пароль",
        validators=[DataRequired(), Length(min=8, max=64, message="Минимум 8 символов."), bcrypt_length],
    )
    confirm_password = PasswordField(
        "Подтвердите новый пароль",
        validators=[DataRequired(), EqualTo("new_password", message="Пароли не совпадают.")],
    )
    submit = SubmitField("Обновить пароль")


class BookingForm(FlaskForm):
    booking_date = DateField("Дата съёмки", validators=[DataRequired(message="Выберите дату.")], format="%Y-%m-%d")
    start_hour = SelectField(
        "Время начала",
        coerce=int,
        choices=[(h, f"{h:02d}:00") for h in range(8, 22)],
        validators=[DataRequired()],
    )
    duration_hours = IntegerField(
        "Длительность (часов)",
        validators=[DataRequired(), NumberRange(min=1, max=12, message="От 1 до 12 часов.")],
        default=2,
    )
    needs_makeup_room = BooleanField("Арендовать гримёрную")
    equipment_id = SelectField("Доп. оборудование", coerce=int, validators=[Optional()])
    equipment_qty = IntegerField("Кол-во", validators=[Optional(), NumberRange(min=1, max=10)], default=1)
    notes = TextAreaField("Пожелания к съёмке", validators=[Optional(), Length(max=300)])
    submit = SubmitField("Забронировать зал")


class ReviewForm(FlaskForm):
    rating = SelectField(
        "Оценка",
        coerce=int,
        choices=[(5, "5 — Превосходно"), (4, "4 — Хорошо"), (3, "3 — Нормально"), (2, "2 — Плохо"), (1, "1 — Ужасно")],
        validators=[DataRequired(), NumberRange(min=1, max=5)],
    )
    comment = TextAreaField("Ваш отзыв", validators=[DataRequired(), Length(min=5, max=500)])
    submit = SubmitField("Опубликовать отзыв")


class FeedbackForm(FlaskForm):
    name = StringField("Ваше имя", validators=[DataRequired(), Length(min=2, max=100)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    subject = StringField("Тема обращения", validators=[DataRequired(), Length(min=3, max=150)])
    message = TextAreaField("Сообщение", validators=[DataRequired(), Length(min=10, max=2000)])
    submit = SubmitField("Отправить сообщение")


class AdminCreateUserForm(FlaskForm):
    username = StringField(
        "Логин",
        validators=[DataRequired(), Length(min=3, max=64), Regexp(USERNAME_REGEX, message="Недопустимый формат логина.")],
    )
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    full_name = StringField("ФИО", validators=[DataRequired(), Length(min=2, max=120)])
    role = SelectField(
        "Роль",
        choices=[("client", "Клиент"), ("staff", "Сотрудник"), ("admin", "Администратор")],
        validators=[DataRequired()],
    )
    phone = StringField("Телефон", validators=[Optional(), Regexp(PHONE_REGEX, message="Некорректный формат телефона.")])
    password = PasswordField("Пароль", validators=[DataRequired(), Length(min=8, max=64), bcrypt_length])
    submit = SubmitField("Создать пользователя")


class AdminEditUserForm(FlaskForm):
    full_name = StringField("ФИО", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Email", validators=[DataRequired(), Email(), Length(max=120)])
    phone = StringField("Телефон", validators=[Optional(), Regexp(PHONE_REGEX, message="Некорректный формат телефона.")])
    role = SelectField(
        "Роль",
        choices=[("client", "Клиент"), ("staff", "Сотрудник"), ("admin", "Администратор")],
        validators=[DataRequired()],
    )
    is_active = BooleanField("Учётная запись активна")
    new_password = PasswordField("Новый пароль (оставьте пустым, если не менять)", validators=[Optional(), Length(min=8, max=64), bcrypt_length])
    submit = SubmitField("Сохранить")


class StudioForm(FlaskForm):
    name = StringField("Название зала", validators=[DataRequired(), Length(min=2, max=100)])
    description = TextAreaField("Описание", validators=[DataRequired(), Length(min=5, max=1000)])
    hourly_rate = DecimalField("Стоимость (руб./час)", places=2, validators=[DataRequired(), NumberRange(min=100, max=500000)])
    area_sqm = IntegerField("Площадь (м²)", validators=[DataRequired(), NumberRange(min=5, max=2000)])
    capacity = IntegerField("Вместимость (чел.)", validators=[DataRequired(), NumberRange(min=1, max=200)])
    has_makeup_room = BooleanField("Есть гримёрная")
    makeup_room_fee = DecimalField("Стоимость гримёрной (руб.)", places=2, validators=[DataRequired(), NumberRange(min=0, max=50000)], default=500)
    is_active = BooleanField("Доступен для бронирования", default=True)
    submit = SubmitField("Сохранить зал")


class EquipmentForm(FlaskForm):
    name = StringField("Название", validators=[DataRequired(), Length(min=2, max=120)])
    category = StringField("Категория", validators=[DataRequired(), Length(min=2, max=60)])
    hourly_rate = DecimalField("Тариф (руб./час)", places=2, validators=[DataRequired(), NumberRange(min=0, max=100000)])
    quantity_total = IntegerField("Количество (шт.)", validators=[DataRequired(), NumberRange(min=1, max=200)], default=1)
    is_active = BooleanField("Активно", default=True)
    submit = SubmitField("Сохранить оборудование")
