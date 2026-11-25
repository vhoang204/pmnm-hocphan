import os
import uuid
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

@app.template_filter('vnd')
def format_vnd(value):
    return f"{int(value):,}".replace(",", ".") + " ₫"

@app.context_processor
def inject_globals():
    cart = session.get('cart', {})
    cart_count = sum(cart.values())
    pending_orders = db.session.query(func.count(Order.id)).filter(Order.status == 'Chờ xác nhận').scalar() or 0
    return dict(cart_count=cart_count, pending_orders=pending_orders)

# ================= PHẦN A: TRANG BÁN HÀNG =================

@app.route('/')
@app.route('/books')
def books():
    q = request.args.get('q', '').strip()
    cat_id = request.args.get('category', type=int)
    query = Book.query
    if q:
        query = query.filter(or_(Book.title.ilike(f'%{q}%'), Book.author.ilike(f'%{q}%')))
    if cat_id:
        query = query.filter(Book.category_id == cat_id)
    book_list = query.order_by(Book.id.asc()).all()
    categories = Category.query.all()
    return render_template('books.html', books=book_list, categories=categories, q=q, cat_id=cat_id)

@app.route('/books/<int:book_id>')
def book_detail(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    in_cart = session.get('cart', {}).get(str(book_id), 0)
    max_add = max(0, book.stock - in_cart)
    return render_template('book_detail.html', book=book, in_cart=in_cart, max_add=max_add)

@app.route('/cart/add/<int:book_id>', methods=['POST'])
def cart_add(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    qty = request.form.get('quantity', 1, type=int)
    cart = session.get('cart', {})
    current_qty = cart.get(str(book_id), 0)

    if qty < 1 or current_qty + qty > book.stock:
        flash(f'Số lượng không hợp lệ (tối đa có thể thêm: {max(0, book.stock - current_qty)}).', 'danger')
    else:
        cart[str(book_id)] = current_qty + qty
        session['cart'] = cart
        flash(f'✓ Đã thêm {qty} × {book.title} vào giỏ hàng.', 'success')

    next_url = request.form.get('next') or url_for('books')
    return redirect(next_url)

@app.route('/cart')
def cart():
    cart_dict = session.get('cart', {})
    items = []
    subtotal = 0
    for b_id, qty in list(cart_dict.items()):
        book = db.session.get(Book, int(b_id))
        if book:
            line_total = book.price * qty
            subtotal += line_total
            items.append({'book': book, 'quantity': qty, 'line_total': line_total})
    return render_template('cart.html', items=items, subtotal=subtotal)

@app.route('/cart/update/<int:book_id>', methods=['POST'])
def cart_update(book_id):
    book = db.session.get(Book, book_id) or abort(404)
    action = request.form.get('action')
    cart = session.get('cart', {})
    key = str(book_id)

    if key in cart:
        if action == 'inc' and cart[key] < book.stock:
            cart[key] += 1
        elif action == 'dec':
            cart[key] -= 1
            if cart[key] <= 0:
                del cart[key]
        elif action == 'remove':
            del cart[key]
        session['cart'] = cart
    return redirect(url_for('cart'))

@app.route('/cart/clear', methods=['POST'])
def cart_clear():
    session.pop('cart', None)
    flash('Đã xoá toàn bộ giỏ hàng.', 'info')
    return redirect(url_for('cart'))

@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    cart_dict = session.get('cart', {})
    if not cart_dict:
        flash('Giỏ hàng của bạn đang trống!', 'warning')
        return redirect(url_for('cart'))

    items = []
    subtotal = 0
    for b_id, qty in cart_dict.items():
        book = db.session.get(Book, int(b_id))
        if book:
            line_total = book.price * qty
            subtotal += line_total
            items.append({'book': book, 'quantity': qty, 'line_total': line_total})

    shipping_fee = 0 if subtotal >= 200000 else 20000
    total = subtotal + shipping_fee
    form = CheckoutForm()

    if form.validate_on_submit():
        for item in items:
            db.session.refresh(item['book'])
            if item['quantity'] > item['book'].stock:
                flash(f'Sách "{item["book"].title}" chỉ còn {item["book"].stock} cuốn, không đủ hàng!', 'danger')
                return redirect(url_for('cart'))

        order = Order(
            customer_name=form.customer_name.data.strip(),
            phone=form.phone.data.strip(),
            email=form.email.data.strip() if form.email.data else None,
            address=form.address.data.strip(),
            note=form.note.data.strip() if form.note.data else None,
            payment_method=form.payment_method.data,
            subtotal=subtotal,
            shipping_fee=shipping_fee,
            total=total,
            status='Chờ xác nhận'
        )
        db.session.add(order)
        db.session.flush()

        for item in items:
            order_item = OrderItem(
                order_id=order.id,
                book_id=item['book'].id,
                quantity=item['quantity'],
                unit_price=item['book'].price
            )
            item['book'].stock -= item['quantity']
            db.session.add(order_item)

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
    total_books = db.session.query(func.count(Book.id)).scalar() or 0
    pending_count = db.session.query(func.count(Order.id)).filter(Order.status == 'Chờ xác nhận').scalar() or 0
    now = datetime.now()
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

    query = Book.query
    if q:
        query = query.filter(or_(Book.title.ilike(f'%{q}%'), Book.author.ilike(f'%{q}%')))
    if cat_id:
        query = query.filter(Book.category_id == cat_id)
    if stock_filter == 'in_stock':
        query = query.filter(Book.stock > 5)
    elif stock_filter == 'low_stock':
        query = query.filter(Book.stock > 0, Book.stock <= 5)
    elif stock_filter == 'out_of_stock':
        query = query.filter(Book.stock == 0)

    pagination = query.order_by(Book.id.desc()).paginate(page=page, per_page=5, error_out=False)
    categories = Category.query.all()
    return render_template('admin/books.html', pagination=pagination, categories=categories,
                           q=q, cat_id=cat_id, stock_filter=stock_filter)

def save_cover(file_storage):
    ext = os.path.splitext(file_storage.filename)[1].lower()
    filename = f"{uuid.uuid4().hex}{ext}"
    file_storage.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
    return filename

@app.route('/admin/books/new', methods=['GET', 'POST'])
@app.route('/admin/books/<int:book_id>/edit', methods=['GET', 'POST'])
def admin_book_form(book_id=None):
    book = db.session.get(Book, book_id) if book_id else None
    if book_id and not book:
        abort(404)

    form = BookForm(obj=book)
    form.category_id.choices = [(c.id, c.name) for c in Category.query.all()]

    if form.validate_on_submit():
        dup = Book.query.filter(func.lower(Book.title) == form.title.data.strip().lower())
        if book:
            dup = dup.filter(Book.id != book.id)
        if dup.first():
            form.title.errors.append('Tên sách đã tồn tại.')
        else:
            if not book:
                book = Book()
                db.session.add(book)
            book.title = form.title.data.strip()
            book.author = form.author.data.strip()
            book.category_id = form.category_id.data
            book.publish_year = form.publish_year.data
            book.price = form.price.data
            book.stock = form.stock.data
            book.description = form.description.data

            if form.cover_image.data:
                if book.cover_image:
                    old_path = os.path.join(app.config['UPLOAD_FOLDER'], book.cover_image)
                    if os.path.exists(old_path):
                        os.remove(old_path)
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
        return redirect(url_for('admin_books'))
    if book.cover_image:
        old_path = os.path.join(app.config['UPLOAD_FOLDER'], book.cover_image)
        if os.path.exists(old_path):
            os.remove(old_path)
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
        name_clean = form.name.data.strip()
        dup = Category.query.filter(func.lower(Category.name) == name_clean.lower())
        if edit_cat:
            dup = dup.filter(Category.id != edit_cat.id)
        if dup.first():
            form.name.errors.append('Danh mục đã tồn tại.')
        else:
            if edit_cat:
                edit_cat.name = name_clean
                flash('Đã cập nhật danh mục.', 'success')
            else:
                db.session.add(Category(name=name_clean))
                flash('Đã thêm danh mục mới.', 'success')
            db.session.commit()
            return redirect(url_for('admin_categories'))

    cat_stats = db.session.query(Category, func.count(Book.id)).outerjoin(Book).group_by(Category.id).all()
    return render_template('admin/categories.html', cat_stats=cat_stats, form=form, edit_cat=edit_cat)

@app.route('/admin/categories/<int:cat_id>/delete', methods=['POST'])
def admin_category_delete(cat_id):
    cat = db.session.get(Category, cat_id) or abort(404)
    if len(cat.books) > 0:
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

    counts_raw = db.session.query(Order.status, func.count(Order.id)).group_by(Order.status).all()
    status_counts = dict(counts_raw)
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
    valid_transitions = {
        'Chờ xác nhận': ['Đang giao', 'Đã huỷ'],
        'Đang giao': ['Hoàn tất', 'Đã huỷ'],
        'Hoàn tất': [],
        'Đã huỷ': []
    }

    if request.method == 'POST':
        new_status = request.form.get('status')
        if new_status in valid_transitions.get(order.status, []):
            order.status = new_status
            if new_status == 'Đã huỷ':
                for item in order.items:
                    item.book.stock += item.quantity
            db.session.add(OrderHistory(order_id=order.id, status=new_status))
            db.session.commit()
            flash(f'Đã cập nhật trạng thái đơn #{order.id} sang "{new_status}".', 'success')
        else:
            flash('Chuyển trạng thái không hợp lệ!', 'danger')
        return redirect(url_for('admin_order_detail', order_id=order.id))

    return render_template('admin/order_detail.html', order=order, next_statuses=valid_transitions[order.status])

def seed_data():
    if Category.query.first():
        return
    cats = [Category(name=n) for n in ['Lập trình', 'Cơ sở dữ liệu', 'Công cụ', 'Mạng', 'Kỹ năng lập trình', 'Thiết kế']]
    db.session.add_all(cats)
    db.session.flush()
    books = [
        Book(title='Lập trình Python cơ bản', author='Nguyễn Văn A', price=95000, stock=30, category_id=cats[0].id),
        Book(title='Giáo trình Flask', author='Miguel Grinberg', price=120000, stock=20, category_id=cats[0].id),
        Book(title='Cơ sở dữ liệu', author='Trần Văn B', price=85000, stock=0, category_id=cats[1].id),
        Book(title='Pro Git', author='Scott Chacon', price=150000, stock=15, category_id=cats[2].id),
        Book(title='Mạng máy tính', author='Lê Văn C', price=110000, stock=12, category_id=cats[3].id),
        Book(title='Clean Code', author='Robert C. Martin', price=180000, stock=5, publish_year=2008, category_id=cats[4].id),
    ]
    db.session.add_all(books)
    db.session.commit()

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        seed_data()
    app.run(debug=True)