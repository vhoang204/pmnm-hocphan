import os, uuid
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import func, or_
from models import db, Category, Book, Order, OrderItem, OrderHistory
from forms import CheckoutForm, BookForm, CategoryForm

app = Flask(__name__)
app.config['SECRET_KEY'] = 'song-huong-bookstore-secret-key'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///bookstore.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads')

db.init_app(app)
csrf = CSRFProtect(app)

VALID_TRANSITIONS = {
    'Chờ xác nhận': ['Đang giao', 'Đã huỷ'],
    'Đang giao': ['Hoàn tất', 'Đã huỷ'],
    'Hoàn tất': [],
    'Đã huỷ': [],
}

@app.template_filter('vnd')
def format_vnd(value):
    return f"{int(value):,}".replace(",", ".") + " ₫"

@app.context_processor
def inject_globals():
    cart_count = sum(session.get('cart', {}).values())
    pending_orders = db.session.query(func.count(Order.id)).filter(Order.status == 'Chờ xác nhận').scalar() or 0
    return dict(cart_count=cart_count, pending_orders=pending_orders)

# ================= HÀM PHỤ DÙNG CHUNG =================

# Đọc giỏ hàng từ session, luôn lấy đơn giá mới nhất từ CSDL
def get_cart_items():
    items, subtotal = [], 0
    for b_id, qty in session.get('cart', {}).items():
        book = db.session.get(Book, int(b_id))
        if book:
            line_total = book.price * qty
            subtotal += line_total
            items.append({'book': book, 'quantity': qty, 'line_total': line_total})
    return items, subtotal

# Lọc sách theo từ khoá (tên sách / tác giả) và danh mục
def filter_books_query(q, cat_id):
    query = Book.query
    if q:
        query = query.filter(or_(Book.title.ilike(f'%{q}%'), Book.author.ilike(f'%{q}%')))
    if cat_id:
        query = query.filter(Book.category_id == cat_id)
    return query

# Kiểm tra trùng tên (không phân biệt hoa thường), loại trừ bản ghi đang sửa
def is_duplicate(model, field, value, exclude_id=None):
    query = model.query.filter(func.lower(field) == value.lower())
    if exclude_id:
        query = query.filter(model.id != exclude_id)
    return query.first() is not None

def save_cover(file_storage):
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    filename = f"{uuid.uuid4().hex}{os.path.splitext(file_storage.filename)[1].lower()}"
    file_storage.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
    return filename

# Xoá ảnh bìa cũ trên ổ đĩa khi cập nhật ảnh mới hoặc xoá sách
def remove_cover(filename):
    if filename:
        path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        if os.path.exists(path):
            os.remove(path)

# ================= PHẦN A: TRANG BÁN HÀNG =================

@app.route('/')
@app.route('/books')
def books():
    q = request.args.get('q', '').strip()
    cat_id = request.args.get('category', type=int)
    book_list = filter_books_query(q, cat_id).order_by(Book.id.asc()).all()
    return render_template('books.html', books=book_list, categories=Category.query.all(), q=q, cat_id=cat_id)

@app.route('/books/<int:book_id>')
def book_detail(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    in_cart = session.get('cart', {}).get(str(book_id), 0)
    return render_template('book_detail.html', book=book, in_cart=in_cart, max_add=max(0, book.stock - in_cart))

@app.route('/cart/add/<int:book_id>', methods=['POST'])
def cart_add(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    qty = request.form.get('quantity', 1, type=int)
    cart, key = session.get('cart', {}), str(book_id)
    current_qty = cart.get(key, 0)
    if qty < 1 or current_qty + qty > book.stock:
        flash(f'Số lượng không hợp lệ (tối đa có thể thêm: {max(0, book.stock - current_qty)}).', 'danger')
    else:
        cart[key] = current_qty + qty
        session['cart'] = cart
        flash(f'✓ Đã thêm {qty} × {book.title} vào giỏ hàng.', 'success')
    return redirect(request.form.get('next') or url_for('books'))

@app.route('/cart')
def cart():
    items, subtotal = get_cart_items()
    return render_template('cart.html', items=items, subtotal=subtotal)

@app.route('/cart/update/<int:book_id>', methods=['POST'])
def cart_update(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    action = request.form.get('action')
    cart, key = session.get('cart', {}), str(book_id)
    if key in cart:
        if action == 'inc' and cart[key] < book.stock:
            cart[key] += 1
        elif action == 'dec' and cart[key] > 1:
            cart[key] -= 1
        elif action in ('dec', 'remove'):
            cart.pop(key)
        session['cart'] = cart
    return redirect(url_for('cart'))

@app.route('/cart/clear', methods=['POST'])
def cart_clear():
    session.pop('cart', None)
    flash('Đã xoá toàn bộ giỏ hàng.', 'info')
    return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    items, subtotal = get_cart_items()
    if not items:
        flash('Giỏ hàng của bạn đang trống!', 'warning')
        return redirect(url_for('cart'))
    shipping_fee = 0 if subtotal >= 200000 else 20000
    total = subtotal + shipping_fee
    form = CheckoutForm()
    if form.validate_on_submit():
        # Kiểm tra lại tồn kho thực tế từ DB trước khi tạo đơn
        for item in items:
            db.session.refresh(item['book'])
            if item['quantity'] > item['book'].stock:
                flash(f'Sách "{item["book"].title}" chỉ còn {item["book"].stock} cuốn, không đủ hàng!', 'danger')
                return redirect(url_for('cart'))
        order = Order(
            customer_name=form.customer_name.data.strip(), phone=form.phone.data.strip(),
            email=(form.email.data or '').strip() or None, address=form.address.data.strip(),
            note=(form.note.data or '').strip() or None, payment_method=form.payment_method.data,
            subtotal=subtotal, shipping_fee=shipping_fee, total=total, status='Chờ xác nhận'
        )
        db.session.add(order)
        db.session.flush()  # Lấy order.id để gắn cho OrderItem & OrderHistory trước khi commit
        for item in items:
            book = item['book']
            db.session.add(OrderItem(order_id=order.id, book_id=book.id, quantity=item['quantity'], unit_price=book.price))
            book.stock -= item['quantity']
        db.session.add(OrderHistory(order_id=order.id, status='Đặt hàng'))
        db.session.commit()
        session.pop('cart', None)
        flash('Đặt hàng thành công!', 'success')
        return redirect(url_for('order_success', order_id=order.id))
    return render_template('checkout.html', form=form, items=items, subtotal=subtotal, shipping_fee=shipping_fee, total=total)

@app.route('/orders/<int:order_id>')
def order_success(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    return render_template('order_detail.html', order=order)

# ================= PHẦN B: TRANG QUẢN TRỊ =================

@app.route('/admin')
def admin_dashboard():
    now = datetime.now()
    total_books = db.session.query(func.count(Book.id)).scalar() or 0
    pending_count = db.session.query(func.count(Order.id)).filter(Order.status == 'Chờ xác nhận').scalar() or 0
    monthly_revenue = db.session.query(func.sum(Order.total)).filter(
        Order.status == 'Hoàn tất',
        func.extract('month', Order.created_at) == now.month,
        func.extract('year', Order.created_at) == now.year
    ).scalar() or 0
    low_stock_books = Book.query.filter(Book.stock <= 5).order_by(Book.stock.asc()).all()
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(5).all()
    return render_template('admin/dashboard.html', total_books=total_books, pending_count=pending_count,
                           monthly_revenue=monthly_revenue, low_stock_books=low_stock_books, recent_orders=recent_orders)

@app.route('/admin/books')
def admin_books():
    page = request.args.get('page', 1, type=int)
    q = request.args.get('q', '').strip()
    cat_id = request.args.get('category', type=int)
    stock_filter = request.args.get('stock', '')
    query = filter_books_query(q, cat_id)
    stock_map = {'in_stock': Book.stock > 5, 'low_stock': Book.stock.between(1, 5), 'out_of_stock': Book.stock == 0}
    if stock_filter in stock_map:
        query = query.filter(stock_map[stock_filter])
    pagination = query.order_by(Book.id.desc()).paginate(page=page, per_page=5, error_out=False)
    return render_template('admin/books.html', pagination=pagination, categories=Category.query.all(),
                           q=q, cat_id=cat_id, stock_filter=stock_filter)

@app.route('/admin/books/new', methods=['GET', 'POST'])
@app.route('/admin/books/<int:book_id>/edit', methods=['GET', 'POST'])
def admin_book_form(book_id=None):
    book = (db.session.get(Book, book_id) or abort(404)) if book_id else None
    form = BookForm(obj=book)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]
    if form.validate_on_submit():
        title = form.title.data.strip()
        if is_duplicate(Book, Book.title, title, book_id):
            form.title.errors.append('Tên sách đã tồn tại.')
        else:
            if not book:
                book = Book()
                db.session.add(book)
            book.title = title
            book.author = form.author.data.strip()
            book.category_id = form.category_id.data
            book.publish_year = form.publish_year.data
            book.price = form.price.data
            book.stock = form.stock.data
            book.description = form.description.data
            if form.cover_image.data:
                remove_cover(book.cover_image)
                book.cover_image = save_cover(form.cover_image.data)
            db.session.commit()
            flash('Đã lưu thông tin sách thành công.', 'success')
            return redirect(url_for('admin_books'))
    return render_template('admin/book_form.html', form=form, book=book)

@app.route('/admin/books/<int:book_id>/delete', methods=['POST'])
def admin_book_delete(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    if book.order_items:
        flash(f'Không thể xoá "{book.title}" vì sách đã có trong đơn hàng.', 'danger')
    else:
        remove_cover(book.cover_image)
        db.session.delete(book)
        db.session.commit()
        flash('Đã xoá sách.', 'success')
    return redirect(url_for('admin_books'))

@app.route('/admin/categories', methods=['GET', 'POST'])
def admin_categories():
    edit_id = request.args.get('edit', type=int)
    edit_cat = db.session.get(Category, edit_id) if edit_id else None
    form = CategoryForm(obj=edit_cat)
    if form.validate_on_submit():
        name = form.name.data.strip()
        if is_duplicate(Category, Category.name, name, edit_id):
            form.name.errors.append('Danh mục đã tồn tại.')
        else:
            if edit_cat:
                edit_cat.name = name
                flash('Đã cập nhật danh mục.', 'success')
            else:
                db.session.add(Category(name=name))
                flash('Đã thêm danh mục mới.', 'success')
            db.session.commit()
            return redirect(url_for('admin_categories'))
    cat_stats = db.session.query(Category, func.count(Book.id)).outerjoin(Book).group_by(Category.id).all()
    return render_template('admin/categories.html', cat_stats=cat_stats, form=form, edit_cat=edit_cat)

@app.route('/admin/categories/<int:cat_id>/delete', methods=['POST'])
def admin_category_delete(cat_id):
    cat = db.session.get(Category, cat_id) or abort(404)
    if cat.books:
        flash(f'Không thể xoá "{cat.name}": còn {len(cat.books)} sách.', 'danger')
    else:
        db.session.delete(cat)
        db.session.commit()
        flash('Đã xoá danh mục.', 'success')
    return redirect(url_for('admin_categories'))

@app.route('/admin/orders')
def admin_orders():
    status = request.args.get('status', '')
    q = request.args.get('q', '').strip()
    page = request.args.get('page', 1, type=int)
    status_counts = dict(db.session.query(Order.status, func.count(Order.id)).group_by(Order.status).all())
    total_all = sum(status_counts.values())
    query = Order.query
    if status:
        query = query.filter(Order.status == status)
    if q:
        clean_id = q.lstrip('#')
        conds = [Order.customer_name.ilike(f'%{q}%'), Order.phone.ilike(f'%{q}%')]
        if clean_id.isdigit():
            conds.append(Order.id == int(clean_id))
        query = query.filter(or_(*conds))
    filtered_sum = query.with_entities(func.sum(Order.total)).scalar() or 0
    pagination = query.order_by(Order.created_at.desc()).paginate(page=page, per_page=10, error_out=False)
    return render_template('admin/orders.html', pagination=pagination, status=status, q=q,
                           status_counts=status_counts, total_all=total_all, filtered_sum=filtered_sum)

@app.route('/admin/orders/<int:order_id>', methods=['GET', 'POST'])
def admin_order_detail(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    next_statuses = VALID_TRANSITIONS.get(order.status, [])
    if request.method == 'POST':
        new_status = request.form.get('status')
        if new_status in next_statuses:
            order.status = new_status
            # Hoàn lại tồn kho khi đơn hàng chuyển sang Đã huỷ
            if new_status == 'Đã huỷ':
                for item in order.items:
                    item.book.stock += item.quantity
            db.session.add(OrderHistory(order_id=order.id, status=new_status))
            db.session.commit()
            flash(f'Đã cập nhật trạng thái đơn #{order.id} sang "{new_status}".', 'success')
        else:
            flash('Chuyển trạng thái không hợp lệ!', 'danger')
        return redirect(url_for('admin_order_detail', order_id=order.id))
    return render_template('admin/order_detail.html', order=order, next_statuses=next_statuses)

def seed_data():
    if Category.query.first():
        return
    cats = [Category(name=n) for n in ['Lập trình', 'Cơ sở dữ liệu', 'Công cụ', 'Mạng', 'Kỹ năng lập trình', 'Thiết kế']]
    db.session.add_all(cats)
    db.session.flush()
    db.session.add_all([
        Book(title='Lập trình Python cơ bản', author='Nguyễn Văn A', price=95000, stock=30, category_id=cats[0].id),
        Book(title='Giáo trình Flask', author='Miguel Grinberg', price=120000, stock=20, category_id=cats[0].id),
        Book(title='Cơ sở dữ liệu', author='Trần Văn B', price=85000, stock=0, category_id=cats[1].id),
        Book(title='Pro Git', author='Scott Chacon', price=150000, stock=15, category_id=cats[2].id),
        Book(title='Mạng máy tính', author='Lê Văn C', price=110000, stock=12, category_id=cats[3].id),
        Book(title='Clean Code', author='Robert C. Martin', price=180000, stock=5, publish_year=2008, category_id=cats[4].id),
    ])
    db.session.commit()

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        seed_data()
    app.run(debug=True)