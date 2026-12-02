from datetime import datetime
from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileAllowed
from wtforms import StringField, IntegerField, TextAreaField, SelectField, RadioField
from wtforms.validators import DataRequired, Optional, Email, NumberRange, Regexp, ValidationError

CURRENT_YEAR = datetime.now().year

class CheckoutForm(FlaskForm):
    customer_name = StringField('Họ tên *', [DataRequired('Vui lòng nhập họ tên.')])
    phone = StringField('Số điện thoại *', [
        DataRequired('Vui lòng nhập số điện thoại.'),
        Regexp(r'^0\d{9}$', message='Số điện thoại gồm 10 chữ số, bắt đầu bằng 0.')
    ])
    email = StringField('Email', [Optional(), Email('Email không đúng định dạng.')])
    address = StringField('Địa chỉ giao hàng *', [DataRequired('Vui lòng nhập địa chỉ giao hàng.')])
    note = StringField('Ghi chú', [Optional()])
    payment_method = RadioField('Thanh toán *', choices=[
        ('Tiền mặt khi nhận hàng', 'Tiền mặt khi nhận hàng'),
        ('Chuyển khoản', 'Chuyển khoản')
    ], default='Tiền mặt khi nhận hàng')

class BookForm(FlaskForm):
    title = StringField('Tên sách *', [DataRequired('Tên sách bắt buộc.')])
    author = StringField('Tác giả *', [DataRequired('Tác giả bắt buộc.')])
    category_id = SelectField('Danh mục *', coerce=int, validators=[DataRequired()])
    publish_year = IntegerField('Năm xuất bản', [Optional(), NumberRange(1900, CURRENT_YEAR, f'Năm từ 1900 đến {CURRENT_YEAR}.')])
    price = IntegerField('Giá (đồng) *', [DataRequired('Giá bắt buộc.'), NumberRange(min=1000, message='Giá tối thiểu 1.000 đ.')])
    stock = IntegerField('Tồn kho *', [NumberRange(min=0, message='Tồn kho không âm.')])
    description = TextAreaField('Mô tả', [Optional()])
    cover_image = FileField('Ảnh bìa', [FileAllowed(['jpg', 'jpeg', 'png', 'webp'], 'Chỉ chấp nhận JPG, PNG, WEBP.')])

    # Kiểm tra dung lượng ảnh bìa tối đa 2MB
    def validate_cover_image(self, field):
        if field.data:
            field.data.seek(0, 2)
            size = field.data.tell()
            field.data.seek(0)
            if size > 2 * 1024 * 1024:
                raise ValidationError('Kích thước ảnh tối đa 2 MB.')

class CategoryForm(FlaskForm):
    name = StringField('Tên *', [DataRequired('Tên danh mục không được trống.')])