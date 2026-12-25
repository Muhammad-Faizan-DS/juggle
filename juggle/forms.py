"""Forms. All validation here runs on the server."""
from zoneinfo import available_timezones

from flask_wtf import FlaskForm
from wtforms import (
    BooleanField,
    DateField,
    DateTimeLocalField,
    EmailField,
    IntegerField,
    PasswordField,
    SelectField,
    SelectMultipleField,
    StringField,
    TextAreaField,
    TimeField,
)
from wtforms.validators import (
    DataRequired,
    EqualTo,
    InputRequired,
    Length,
    NumberRange,
    Optional,
    Regexp,
)
from wtforms.widgets import CheckboxInput, ColorInput, ListWidget

from .extensions import db
from .resources import BY_MODEL
from .services.clock import to_minutes

EMAIL_PATTERN = Regexp(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", message="Enter a valid email address.")


def strip(value):
    return value.strip() if isinstance(value, str) else value


def strip_or_none(value):
    return strip(value) or None


def one_line_end(value):
    """Browsers send two characters for each line end. Platforms count one."""
    return value.replace("\r\n", "\n") if value else value


def optional_int(value):
    return int(value) if value not in (None, "") else None


def timezone_choices():
    return [(name, name.replace("_", " ")) for name in sorted(available_timezones())]


def drop_null(value):
    """Postgres refuses text that contains a null character."""
    return value.replace("\0", "") if isinstance(value, str) else value


class Form(FlaskForm):
    """The base of every form here."""

    class Meta(FlaskForm.Meta):
        def bind_field(self, form, unbound_field, options):
            filters = [drop_null, *unbound_field.kwargs.get("filters", [])]
            return unbound_field.bind(form=form, **{**options, "filters": filters})


class CheckboxListField(SelectMultipleField):
    widget = ListWidget(prefix_label=False)
    option_widget = CheckboxInput()


class SignupForm(Form):
    name = StringField(
        "Your name", filters=[strip], validators=[DataRequired(), Length(max=80)],
        render_kw={"autocomplete": "name"},
    )
    email = EmailField(
        "Email", filters=[strip], validators=[DataRequired(), Length(max=120), EMAIL_PATTERN],
        render_kw={"autocomplete": "email"},
    )
    password = PasswordField(
        "Password", validators=[InputRequired(), Length(min=8, max=128)],
        description="At least 8 characters.", render_kw={"autocomplete": "new-password"},
    )
    confirm = PasswordField(
        "Password again",
        validators=[InputRequired(), EqualTo("password", message="The passwords do not match.")],
        render_kw={"autocomplete": "new-password"},
    )


class LoginForm(Form):
    email = EmailField(
        "Email", filters=[strip], validators=[DataRequired()], render_kw={"autocomplete": "email"}
    )
    password = PasswordField(
        "Password", validators=[InputRequired()], render_kw={"autocomplete": "current-password"}
    )


class RolesForm(Form):
    packs = CheckboxListField("Roles", coerce=int)


class CustomRoleForm(Form):
    name = StringField("What is this role called?", filters=[strip], validators=[DataRequired(), Length(max=60)])
    weekly_hours = IntegerField(
        "Flexible hours a week", default=5, validators=[InputRequired(), NumberRange(0, 100)]
    )
    people = StringField("Who is involved?", filters=[strip_or_none], validators=[Optional(), Length(max=200)])
    has_fixed_times = BooleanField("It has fixed times, like meetings or training")
    has_deadlines = BooleanField("It has deadlines")
    has_projects = BooleanField("It has bigger projects")
    has_repeating_work = BooleanField("It has work that repeats")
    has_goals = BooleanField("It has goals I want to measure")


class ProfileForm(Form):
    name = StringField("Name", filters=[strip], validators=[DataRequired(), Length(max=80)])
    timezone = SelectField("Timezone", choices=timezone_choices)
    wake_time = TimeField("Wake up", validators=[InputRequired()])
    sleep_time = TimeField("Asleep by", validators=[InputRequired()])
    peak_energy = SelectField(
        "Best focus", choices=[("morning", "Morning"), ("afternoon", "Afternoon"), ("evening", "Evening")]
    )
    block_minutes = IntegerField("Longest work block in minutes", validators=[InputRequired(), NumberRange(20, 180)])
    buffer_percent = IntegerField("Free time to keep empty (%)", validators=[InputRequired(), NumberRange(0, 80)])


class FocusForm(Form):
    focus_role_id = SelectField("Focus role", coerce=optional_int, validators=[Optional()])


class DayChangedForm(Form):
    reason = StringField("In your words", filters=[strip], validators=[DataRequired(), Length(max=200)])
    start_time = TimeField("Not free from", validators=[Optional()])
    end_time = TimeField("until", validators=[Optional()])

    def validate(self, extra_validators=None):
        """Checked here because an empty optional field skips its own checks."""
        if not super().validate(extra_validators):
            return False
        start, end = self.start_time.data, self.end_time.data
        if (start is None) != (end is None):
            self.end_time.errors = ["Fill in both times, or leave both empty."]
        elif end is not None and end <= start:
            self.end_time.errors = ["End must be later than start."]
        return not self.end_time.errors

    def busy_minutes(self):
        """(start, end) in minutes, or nothing when no times were given."""
        if self.start_time.data is None:
            return ()
        return to_minutes(self.start_time.data), to_minutes(self.end_time.data)


class CheckInForm(Form):
    energy = SelectField(
        "Energy today", coerce=int, default=3,
        choices=[(1, "1 - Empty"), (2, "2 - Low"), (3, "3 - Okay"), (4, "4 - Good"), (5, "5 - Great")],
    )
    note = StringField("Note", filters=[strip_or_none], validators=[Optional(), Length(max=300)])


class ReviewForm(FocusForm):
    wins = TextAreaField("What went well?", filters=[strip_or_none], validators=[Optional(), Length(max=2000)])
    blockers = TextAreaField("What got in the way?", filters=[strip_or_none], validators=[Optional(), Length(max=2000)])
    lower_targets = BooleanField("Use the suggested smaller targets")


class OrganizationForm(Form):
    name = StringField("Team name", filters=[strip], validators=[DataRequired(), Length(max=100)])
    description = StringField("Description", filters=[strip_or_none], validators=[Optional(), Length(max=300)])


class InviteForm(Form):
    email = EmailField("Their email", filters=[strip], validators=[DataRequired(), EMAIL_PATTERN])
    role_id = SelectField("Access", coerce=int)


class IdeaForm(Form):
    title = StringField("Idea", filters=[strip], validators=[DataRequired(), Length(max=160)])
    pillar_id = SelectField("Topic", coerce=int)
    week = DateField("Week on screen", validators=[Optional()])


class PostingTimesForm(Form):
    posts = IntegerField("Posts a week", validators=[InputRequired(), NumberRange(1, 7)])


class CaptionForm(Form):
    caption = TextAreaField("Words", filters=[strip_or_none, one_line_end], validators=[Optional()])
    everywhere = BooleanField("Use these words on the other platforms too")


class ResultForm(Form):
    views = IntegerField("Views", validators=[InputRequired(), NumberRange(0, 10**9)])
    likes = IntegerField("Likes", validators=[Optional(), NumberRange(0, 10**9)])
    comments = IntegerField("Comments", validators=[Optional(), NumberRange(0, 10**9)])


class CommentForm(Form):
    body = TextAreaField("Comment", filters=[strip], validators=[DataRequired(), Length(max=500)])


class DeleteAccountForm(Form):
    password = PasswordField("Your password", validators=[InputRequired()])


# --- Forms built from a description --------------------------------------------


def reference_choices(field, user):
    """The user's own records, so another person's id can never be chosen."""
    records = db.session.scalars(BY_MODEL[field.ref].query(user)).all()
    choices = sorted(((str(r.id), str(r)) for r in records), key=lambda c: c[1].lower())
    return [("", "Choose…" if field.required else "None")] + choices


def make_field(field, user):
    """Turn a resources.Field into a WTForms field."""
    needed = InputRequired() if field.required else Optional()
    common = {"description": field.help}
    if field.ref:
        return SelectField(
            field.label, coerce=optional_int, validators=[needed],
            choices=reference_choices(field, user), **common,
        )
    if field.kind == "boolean":
        return BooleanField(field.label, **common)
    if field.kind == "choice":
        return SelectField(field.label, choices=field.choices, validators=[needed], **common)
    if field.kind == "integer_choice":
        return SelectField(
            field.label, coerce=optional_int, choices=field.choices, validators=[needed], **common
        )
    if field.kind == "integer":
        return IntegerField(
            field.label, validators=[needed, NumberRange(field.low, field.high)], **common
        )
    if field.kind == "color":
        pattern = Regexp(r"^#[0-9a-fA-F]{6}$", message="Choose a color.")
        return StringField(field.label, widget=ColorInput(), validators=[needed, pattern], **common)
    simple = {"date": DateField, "time": TimeField, "datetime": DateTimeLocalField}
    if field.kind in simple:
        return simple[field.kind](field.label, validators=[needed], **common)
    text_type = TextAreaField if field.kind == "textarea" else StringField
    return text_type(
        field.label,
        validators=[DataRequired() if field.required else Optional(), Length(max=field.limit)],
        filters=[strip if field.required else strip_or_none], **common,
    )


def resource_form(resource, user, **kwargs):
    attributes = {field.name: make_field(field, user) for field in resource.fields}
    return type("ResourceForm", (Form,), attributes)(**kwargs)


NUMBER_LIMITS = {
    "role.weekly_hours": (0, 100), "role.weekly_limit_hours": (0, 100),
    "content.posts_per_week": (0, 7),
}
INTEGER_TARGETS = {"role.priority", "profile.block_minutes", "profile.buffer_percent"}


def question_field(question, value):
    """Turn a signup question into a WTForms field."""
    label, common = question.text, {"description": question.help_text or "", "default": value}
    is_setting = question.target.startswith(("profile.", "role."))
    needed = InputRequired() if is_setting else Optional()
    if question.kind == "timezone":
        return SelectField(
            label, choices=timezone_choices(), render_kw={"data-timezone": ""}, **common
        )
    if question.kind == "choice":
        choices = [(option.value, option.label) for option in question.options]
        if not is_setting:
            choices.insert(0, ("", "Skip"))
        coerce = optional_int if question.target in INTEGER_TARGETS else str
        return SelectField(label, choices=choices, coerce=coerce, validators=[needed], **common)
    if question.kind == "number":
        low, high = NUMBER_LIMITS.get(question.target, (1, 1000))
        return IntegerField(label, validators=[needed, NumberRange(low, high)], **common)
    if question.kind in ("time", "date"):
        field_type = TimeField if question.kind == "time" else DateField
        return field_type(label, validators=[needed], **common)
    return StringField(label, filters=[strip_or_none], validators=[needed, Length(max=80)], **common)


def intake_form(fields):
    return type("IntakeForm", (Form,), fields)()
