"""
Swiggy-like Food Delivery API
==============================
A FastAPI application that simulates a food delivery platform.

Features:
  - User registration & simple email/password session authentication
  - Admin management of restaurants
  - Users can browse / search restaurants
  - Full CRUD for orders
  - Simulated payment flow

Stack: FastAPI · SQLAlchemy 2 · PostgreSQL (Supabase) · passlib/bcrypt
Auth:  No JWT. Login returns a session token (UUID) stored in a server-side
       in-memory dict. Clients send it as the X-Session-Token header.
"""

# ---------------------------------------------------------------------------
# 1. IMPORTS
# ---------------------------------------------------------------------------
import os
import uuid
import random
from datetime import datetime
from typing import List, Optional, Dict

from dotenv import load_dotenv

# FastAPI
from fastapi import FastAPI, Depends, HTTPException, Header, status, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, RedirectResponse

# SQLAlchemy (sync / psycopg2)
from sqlalchemy import (
    create_engine, Column, String, Float, Boolean,
    DateTime, ForeignKey, Text, Enum as SAEnum, text
)
from sqlalchemy.orm import declarative_base, sessionmaker, Session, relationship

# Pydantic v2
from pydantic import BaseModel, EmailStr, Field

# Password hashing – using bcrypt directly (passlib 1.7.4 is incompatible with bcrypt 5.x)
import bcrypt as _bcrypt

import enum

# ---------------------------------------------------------------------------
# 2. CONFIG  –  values loaded from .env
# ---------------------------------------------------------------------------
load_dotenv()

# Supabase PostgreSQL connection (set in .env as DATABASE_URL)
DATABASE_URL: str = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:password@localhost:5432/swiggy"
)

# ---------------------------------------------------------------------------
# 3. DATABASE SETUP
# ---------------------------------------------------------------------------
# psycopg2 doesn't accept the "postgresql+asyncpg" scheme; keep it synchronous.
# Replace "postgresql://" with "postgresql+psycopg2://" if needed automatically.
_db_url = DATABASE_URL.replace("postgresql://", "postgresql+psycopg2://", 1) \
    if DATABASE_URL.startswith("postgresql://") else DATABASE_URL

engine = create_engine(_db_url, pool_pre_ping=True, echo=False)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db() -> Session:
    """Dependency – yields a DB session and guarantees it is closed afterwards."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 4. USER – ORM MODEL
# ---------------------------------------------------------------------------

class User(Base):
    """Represents an application user. `is_admin=True` grants restaurant management rights."""
    __tablename__ = "users"

    id       = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name     = Column(String(100), nullable=False)
    email    = Column(String(255), unique=True, nullable=False, index=True)
    password = Column(String(255), nullable=False)          # bcrypt hash
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    orders = relationship("Order", back_populates="user", cascade="all, delete-orphan")


# ---------------------------------------------------------------------------
# 5. USER – PYDANTIC SCHEMAS
# ---------------------------------------------------------------------------

class UserCreate(BaseModel):
    """Payload for registering a new user."""
    name:     str       = Field(..., min_length=2, max_length=100, examples=["Aman Raj"])
    email:    EmailStr
    password: str       = Field(..., min_length=6, examples=["secret123"])
    is_admin: bool      = False


class UserOut(BaseModel):
    """Public user representation (no password)."""
    id:         str
    name:       str
    email:      EmailStr
    is_admin:   bool
    created_at: datetime

    model_config = {"from_attributes": True}


class LoginRequest(BaseModel):
    """Payload for /auth/login."""
    email:    EmailStr
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    """Returned by /auth/login – contains the session token and full user profile."""
    session_token: str
    user: UserOut


# ---------------------------------------------------------------------------
# 6. AUTH UTILITIES  –  password hashing & in-memory session store
# ---------------------------------------------------------------------------

# In-memory session store: { session_token: user_id }
# NOTE: sessions reset on server restart. For production use Redis or a DB table.
_sessions: Dict[str, str] = {}


def hash_password(plain: str) -> str:
    """Return a bcrypt hash of *plain* (using bcrypt 5.x directly)."""
    return _bcrypt.hashpw(plain.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Return True if *plain* matches the stored bcrypt hash."""
    return _bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


def get_current_user(
    x_session_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> "User":
    """
    FastAPI dependency – look up the session token from the X-Session-Token header
    and return the corresponding User row.

    Raises HTTP 401 if the token is missing, unknown, or the user no longer exists.
    """
    if not x_session_token or x_session_token not in _sessions:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated. Please log in.",
        )
    user_id = _sessions[x_session_token]
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        _sessions.pop(x_session_token, None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists.",
        )
    return user


def require_admin(current_user: "User" = Depends(get_current_user)) -> "User":
    """FastAPI dependency – ensures the caller is an admin user."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required.",
        )
    return current_user


# ---------------------------------------------------------------------------
# 7. FASTAPI APP INSTANCE
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Swiggy-like Food Delivery API",
    description="A demo food-delivery backend with auth, restaurants, orders, search & payments.",
    version="1.0.0",
)

# Serve the frontend SPA from the ./static directory
_static_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

@app.get("/ui", include_in_schema=False)
def serve_ui() -> FileResponse:
    """Serve the single-page frontend."""
    return FileResponse(os.path.join(_static_dir, "index.html"))


# ---------------------------------------------------------------------------
# 8. AUTH / USER ENDPOINTS
# ---------------------------------------------------------------------------

@app.post(
    "/auth/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Auth"],
    summary="Register a new user account",
)
def register(payload: UserCreate, db: Session = Depends(get_db)) -> UserOut:
    """
    Create a new user account.

    - **name**: display name (2-100 chars)
    - **email**: must be unique across the platform
    - **password**: stored as a bcrypt hash (min 6 chars)
    - **is_admin**: set True to create an admin (usually done manually / seeding)
    """
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        )
    user = User(
        name=payload.name,
        email=payload.email,
        password=hash_password(payload.password),
        is_admin=payload.is_admin,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post(
    "/auth/login",
    response_model=LoginResponse,
    tags=["Auth"],
    summary="Login with email and password",
)
def login(
    payload: "LoginRequest",
    db: Session = Depends(get_db),
) -> LoginResponse:
    """
    Authenticate with **email** and **password**.

    On success returns a ``session_token`` (UUID string) and the full user profile.
    The client must send the token in the ``X-Session-Token`` header for all
    subsequent protected requests.
    """
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    session_token = str(uuid.uuid4())
    _sessions[session_token] = user.id
    return LoginResponse(session_token=session_token, user=UserOut.model_validate(user))


@app.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Auth"],
    summary="Invalidate the current session",
)
def logout(x_session_token: Optional[str] = Header(default=None)) -> None:
    """Remove the session token from the server store."""
    if x_session_token:
        _sessions.pop(x_session_token, None)


@app.get(
    "/users/me",
    response_model=UserOut,
    tags=["Auth"],
    summary="Get the currently authenticated user's profile",
)
def me(current_user: User = Depends(get_current_user)) -> UserOut:
    """Return the profile of the caller. Requires a valid X-Session-Token header."""
    return current_user


# ---------------------------------------------------------------------------
# 9. RESTAURANT – ORM MODEL
# ---------------------------------------------------------------------------

class Restaurant(Base):
    """
    Represents a restaurant on the platform.

    Admins can create / update / delete restaurants.
    Any authenticated user can view them.
    """
    __tablename__ = "restaurants"

    id          = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    name        = Column(String(200), nullable=False, index=True)
    cuisine     = Column(String(100), nullable=False)          # e.g. "Indian", "Chinese"
    city        = Column(String(100), nullable=False, index=True)
    address     = Column(Text, nullable=False)
    latitude    = Column(Float, nullable=True)                 # for proximity search
    longitude   = Column(Float, nullable=True)
    rating      = Column(Float, default=0.0)                   # avg rating 0-5
    is_open     = Column(Boolean, default=True)
    created_at  = Column(DateTime, default=datetime.utcnow)

    menu_items  = relationship("MenuItem", back_populates="restaurant", cascade="all, delete-orphan")
    orders      = relationship("Order", back_populates="restaurant")


class MenuItem(Base):
    """An item on a restaurant's menu."""
    __tablename__ = "menu_items"

    id            = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    restaurant_id = Column(String, ForeignKey("restaurants.id"), nullable=False)
    name          = Column(String(200), nullable=False)
    description   = Column(Text, nullable=True)
    price         = Column(Float, nullable=False)
    is_available  = Column(Boolean, default=True)

    restaurant = relationship("Restaurant", back_populates="menu_items")


# ---------------------------------------------------------------------------
# 10. RESTAURANT – PYDANTIC SCHEMAS
# ---------------------------------------------------------------------------

class MenuItemCreate(BaseModel):
    name:         str   = Field(..., examples=["Butter Chicken"])
    description:  Optional[str] = None
    price:        float = Field(..., gt=0, examples=[199.0])
    is_available: bool  = True


class MenuItemOut(MenuItemCreate):
    id:            str
    restaurant_id: str
    model_config = {"from_attributes": True}


class RestaurantCreate(BaseModel):
    name:      str   = Field(..., min_length=2, examples=["Spice Garden"])
    cuisine:   str   = Field(..., examples=["Indian"])
    city:      str   = Field(..., examples=["Mumbai"])
    address:   str   = Field(..., examples=["123 MG Road, Mumbai"])
    latitude:  Optional[float] = None
    longitude: Optional[float] = None
    rating:    float = Field(default=0.0, ge=0, le=5)
    is_open:   bool  = True


class RestaurantUpdate(BaseModel):
    name:      Optional[str]   = None
    cuisine:   Optional[str]   = None
    city:      Optional[str]   = None
    address:   Optional[str]   = None
    latitude:  Optional[float] = None
    longitude: Optional[float] = None
    rating:    Optional[float] = Field(default=None, ge=0, le=5)
    is_open:   Optional[bool]  = None


class RestaurantOut(BaseModel):
    id:         str
    name:       str
    cuisine:    str
    city:       str
    address:    str
    latitude:   Optional[float]
    longitude:  Optional[float]
    rating:     float
    is_open:    bool
    created_at: datetime
    menu_items: List[MenuItemOut] = []
    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# 11. RESTAURANT – ADMIN CRUD ENDPOINTS
# ---------------------------------------------------------------------------

@app.post(
    "/admin/restaurants",
    response_model=RestaurantOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Admin – Restaurants"],
    summary="[Admin] Create a new restaurant",
)
def create_restaurant(
    payload: RestaurantCreate,
    db:      Session = Depends(get_db),
    _admin:  User    = Depends(require_admin),
) -> RestaurantOut:
    """Create a restaurant listing. **Requires admin JWT.**"""
    restaurant = Restaurant(**payload.model_dump())
    db.add(restaurant)
    db.commit()
    db.refresh(restaurant)
    return restaurant


@app.get(
    "/admin/restaurants",
    response_model=List[RestaurantOut],
    tags=["Admin – Restaurants"],
    summary="[Admin] List all restaurants",
)
def admin_list_restaurants(
    db:     Session = Depends(get_db),
    _admin: User    = Depends(require_admin),
) -> List[RestaurantOut]:
    """Return every restaurant (including closed ones). **Requires admin JWT.**"""
    return db.query(Restaurant).all()


@app.put(
    "/admin/restaurants/{restaurant_id}",
    response_model=RestaurantOut,
    tags=["Admin – Restaurants"],
    summary="[Admin] Update a restaurant",
)
def update_restaurant(
    restaurant_id: str,
    payload:       RestaurantUpdate,
    db:            Session = Depends(get_db),
    _admin:        User    = Depends(require_admin),
) -> RestaurantOut:
    """Partially update a restaurant's details. **Requires admin JWT.**"""
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(restaurant, field, value)
    db.commit()
    db.refresh(restaurant)
    return restaurant


@app.delete(
    "/admin/restaurants/{restaurant_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Admin – Restaurants"],
    summary="[Admin] Delete a restaurant",
)
def delete_restaurant(
    restaurant_id: str,
    db:            Session = Depends(get_db),
    _admin:        User    = Depends(require_admin),
) -> None:
    """Permanently delete a restaurant and all its menu items. **Requires admin JWT.**"""
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    db.delete(restaurant)
    db.commit()


@app.post(
    "/admin/restaurants/{restaurant_id}/menu",
    response_model=MenuItemOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Admin – Restaurants"],
    summary="[Admin] Add a menu item to a restaurant",
)
def add_menu_item(
    restaurant_id: str,
    payload:       MenuItemCreate,
    db:            Session = Depends(get_db),
    _admin:        User    = Depends(require_admin),
) -> MenuItemOut:
    """Add a new item to the specified restaurant's menu. **Requires admin JWT.**"""
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    item = MenuItem(restaurant_id=restaurant_id, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@app.delete(
    "/admin/menu/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Admin – Restaurants"],
    summary="[Admin] Remove a menu item",
)
def delete_menu_item(
    item_id: str,
    db:      Session = Depends(get_db),
    _admin:  User    = Depends(require_admin),
) -> None:
    """Delete a menu item by its ID. **Requires admin JWT.**"""
    item = db.query(MenuItem).filter(MenuItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Menu item not found")
    db.delete(item)
    db.commit()


# ---------------------------------------------------------------------------
# 12. ORDER – ENUMS & ORM MODEL
# ---------------------------------------------------------------------------

class OrderStatus(str, enum.Enum):
    """Lifecycle states of a food order."""
    PENDING    = "pending"      # just placed, awaiting restaurant confirmation
    CONFIRMED  = "confirmed"    # restaurant accepted the order
    PREPARING  = "preparing"    # food is being cooked
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED  = "delivered"    # successfully delivered
    CANCELLED  = "cancelled"    # cancelled by user or system


class Order(Base):
    """
    An order placed by a user at a specific restaurant.

    ``items`` is stored as a JSON-like text field for simplicity
    (e.g., ``[{"item_id": "...", "quantity": 2}]``).
    """
    __tablename__ = "orders"

    id            = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id       = Column(String, ForeignKey("users.id"), nullable=False)
    restaurant_id = Column(String, ForeignKey("restaurants.id"), nullable=False)
    items         = Column(Text, nullable=False)         # JSON array of {item_id, quantity}
    total_amount  = Column(Float, nullable=False)
    status        = Column(SAEnum(OrderStatus), default=OrderStatus.PENDING, nullable=False)
    address       = Column(Text, nullable=False)         # delivery address snapshot
    created_at    = Column(DateTime, default=datetime.utcnow)
    updated_at    = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user       = relationship("User", back_populates="orders")
    restaurant = relationship("Restaurant", back_populates="orders")


# ---------------------------------------------------------------------------
# 13. ORDER – PYDANTIC SCHEMAS
# ---------------------------------------------------------------------------

class OrderItemIn(BaseModel):
    """A single line in the order (item + quantity)."""
    item_id:  str
    quantity: int = Field(..., ge=1)


class OrderCreate(BaseModel):
    """Payload for placing a new order."""
    restaurant_id: str
    items:         List[OrderItemIn] = Field(..., min_length=1)
    address:       str = Field(..., min_length=5, examples=["12 Palm Street, Mumbai"])


class OrderStatusUpdate(BaseModel):
    """Payload for updating an order's status."""
    status: OrderStatus


class OrderOut(BaseModel):
    """Public representation of an order."""
    id:            str
    user_id:       str
    restaurant_id: str
    items:         str       # raw JSON string; client should parse
    total_amount:  float
    status:        OrderStatus
    address:       str
    created_at:    datetime
    updated_at:    datetime
    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# 14. ORDER – CRUD ENDPOINTS
# ---------------------------------------------------------------------------

import json as _json   # alias to avoid shadowing built-ins at module level


@app.post(
    "/orders",
    response_model=OrderOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Orders"],
    summary="Place a new order",
)
def place_order(
    payload:      OrderCreate,
    db:           Session = Depends(get_db),
    current_user: User    = Depends(get_current_user),
) -> OrderOut:
    """
    Place a food order at a restaurant.

    - Validates that the restaurant exists and is open.
    - Validates that every requested menu item belongs to that restaurant.
    - Calculates ``total_amount`` from menu item prices × quantities.
    """
    restaurant = db.query(Restaurant).filter(Restaurant.id == payload.restaurant_id).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    if not restaurant.is_open:
        raise HTTPException(status_code=400, detail="Restaurant is currently closed")

    total = 0.0
    validated_items = []
    for line in payload.items:
        item = db.query(MenuItem).filter(
            MenuItem.id == line.item_id,
            MenuItem.restaurant_id == payload.restaurant_id,
        ).first()
        if not item:
            raise HTTPException(
                status_code=404,
                detail=f"Menu item '{line.item_id}' not found in this restaurant",
            )
        if not item.is_available:
            raise HTTPException(
                status_code=400,
                detail=f"Menu item '{item.name}' is currently unavailable",
            )
        total += item.price * line.quantity
        validated_items.append({"item_id": line.item_id, "name": item.name,
                                 "price": item.price, "quantity": line.quantity})

    order = Order(
        user_id       = current_user.id,
        restaurant_id = payload.restaurant_id,
        items         = _json.dumps(validated_items),
        total_amount  = round(total, 2),
        address       = payload.address,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


@app.get(
    "/orders",
    response_model=List[OrderOut],
    tags=["Orders"],
    summary="List all orders for the logged-in user",
)
def list_my_orders(
    db:           Session = Depends(get_db),
    current_user: User    = Depends(get_current_user),
) -> List[OrderOut]:
    """Return every order placed by the authenticated user, newest first."""
    return (
        db.query(Order)
        .filter(Order.user_id == current_user.id)
        .order_by(Order.created_at.desc())
        .all()
    )


@app.get(
    "/orders/{order_id}",
    response_model=OrderOut,
    tags=["Orders"],
    summary="Get details of a specific order",
)
def get_order(
    order_id:     str,
    db:           Session = Depends(get_db),
    current_user: User    = Depends(get_current_user),
) -> OrderOut:
    """
    Retrieve a single order by ID.

    Users can only view their own orders; admins can view any order.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    return order


@app.patch(
    "/orders/{order_id}/status",
    response_model=OrderOut,
    tags=["Orders"],
    summary="[Admin] Update the status of an order",
)
def update_order_status(
    order_id: str,
    payload:  OrderStatusUpdate,
    db:       Session = Depends(get_db),
    _admin:   User    = Depends(require_admin),
) -> OrderOut:
    """
    Advance an order through its lifecycle
    (e.g., pending → confirmed → preparing → out_for_delivery → delivered).
    **Requires admin JWT.**
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    order.status = payload.status
    order.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(order)
    return order


@app.delete(
    "/orders/{order_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Orders"],
    summary="Cancel / delete an order",
)
def cancel_order(
    order_id:     str,
    db:           Session = Depends(get_db),
    current_user: User    = Depends(get_current_user),
) -> None:
    """
    Cancel an order.

    - Users can only cancel their **own** orders.
    - Only orders in ``pending`` or ``confirmed`` state may be cancelled;
      orders that are already out for delivery or delivered cannot be cancelled.
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != current_user.id and not current_user.is_admin:
        raise HTTPException(status_code=403, detail="Access denied")
    if order.status not in (OrderStatus.PENDING, OrderStatus.CONFIRMED):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot cancel an order with status '{order.status.value}'",
        )
    order.status     = OrderStatus.CANCELLED
    order.updated_at = datetime.utcnow()
    db.commit()


# ---------------------------------------------------------------------------
# 15. SEARCH ENDPOINT  –  find restaurants by name / cuisine / city
# ---------------------------------------------------------------------------

@app.get(
    "/restaurants/search",
    response_model=List[RestaurantOut],
    tags=["Restaurants"],
    summary="Search for restaurants (by name, cuisine, or city)",
)
def search_restaurants(
    q:       Optional[str] = Query(None, description="Search term matched against name and cuisine"),
    city:    Optional[str] = Query(None, description="Filter by city (case-insensitive)"),
    cuisine: Optional[str] = Query(None, description="Filter by cuisine type"),
    open_only: bool        = Query(True, description="Only return currently open restaurants"),
    db:      Session       = Depends(get_db),
    _user:   User          = Depends(get_current_user),
) -> List[RestaurantOut]:
    """
    Search for restaurants available on the platform.

    Examples:
    - ``/restaurants/search?q=pizza`` – all restaurants whose name or cuisine contains "pizza"
    - ``/restaurants/search?city=Mumbai&cuisine=Indian`` – filter by city and cuisine
    - ``/restaurants/search?open_only=false`` – include closed restaurants

    Authentication required (any logged-in user).
    """
    query = db.query(Restaurant)

    if open_only:
        query = query.filter(Restaurant.is_open == True)

    if city:
        query = query.filter(Restaurant.city.ilike(f"%{city}%"))

    if cuisine:
        query = query.filter(Restaurant.cuisine.ilike(f"%{cuisine}%"))

    if q:
        query = query.filter(
            Restaurant.name.ilike(f"%{q}%") | Restaurant.cuisine.ilike(f"%{q}%")
        )

    return query.order_by(Restaurant.rating.desc()).all()


@app.get(
    "/restaurants/{restaurant_id}",
    response_model=RestaurantOut,
    tags=["Restaurants"],
    summary="Get details + menu for a specific restaurant",
)
def get_restaurant(
    restaurant_id: str,
    db:    Session = Depends(get_db),
    _user: User    = Depends(get_current_user),
) -> RestaurantOut:
    """Return a single restaurant (including its full menu). Authentication required."""
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    return restaurant


# ---------------------------------------------------------------------------
# 16. PAYMENT – SIMULATED ENDPOINT
# ---------------------------------------------------------------------------
#
#  In a production system you would integrate with a real payment gateway
#  (Razorpay, Stripe, PayU, etc.).  This endpoint demonstrates the interface
#  contract without requiring external API keys.
# ---------------------------------------------------------------------------

class PaymentInitiate(BaseModel):
    """Request body for initiating a payment."""
    order_id:       str
    payment_method: str = Field(..., examples=["upi", "card", "netbanking", "cod"])


class PaymentOut(BaseModel):
    """Simulated payment gateway response."""
    payment_id:     str
    order_id:       str
    amount:         float
    currency:       str = "INR"
    payment_method: str
    status:         str     # "success" | "failed" | "pending"
    message:        str


@app.post(
    "/payments/initiate",
    response_model=PaymentOut,
    tags=["Payments"],
    summary="Initiate payment for an order (simulated)",
)
def initiate_payment(
    payload:      PaymentInitiate,
    db:           Session = Depends(get_db),
    current_user: User    = Depends(get_current_user),
) -> PaymentOut:
    """
    Simulate a payment transaction.

    - Validates that the order belongs to the calling user.
    - Validates that the order is in **pending** state.
    - Randomly simulates a 90 % success / 10 % failure rate to mimic a real gateway.
    - On success, advances the order status to ``confirmed``.

    In production replace the random outcome with an actual gateway SDK call.
    """
    order = db.query(Order).filter(Order.id == payload.order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    if order.status != OrderStatus.PENDING:
        raise HTTPException(
            status_code=400,
            detail=f"Payment can only be initiated for pending orders "
                   f"(current status: {order.status.value})",
        )

    # --- Simulate gateway call ---
    payment_id = "PAY-" + str(uuid.uuid4()).upper()[:12]
    success    = random.random() < 0.90   # 90 % success rate

    if success:
        order.status     = OrderStatus.CONFIRMED
        order.updated_at = datetime.utcnow()
        db.commit()
        return PaymentOut(
            payment_id     = payment_id,
            order_id       = payload.order_id,
            amount         = order.total_amount,
            payment_method = payload.payment_method,
            status         = "success",
            message        = "Payment successful! Your order has been confirmed.",
        )
    else:
        return PaymentOut(
            payment_id     = payment_id,
            order_id       = payload.order_id,
            amount         = order.total_amount,
            payment_method = payload.payment_method,
            status         = "failed",
            message        = "Payment failed. Please retry or use a different payment method.",
        )


# ---------------------------------------------------------------------------
# 17. APP STARTUP – create all tables (idempotent)
# ---------------------------------------------------------------------------

@app.on_event("startup")
def on_startup() -> None:
    """
    Called automatically by FastAPI when the server boots.

    Creates all ORM-mapped tables in the database if they do not already exist.
    Safe to call repeatedly (``checkfirst=True`` is the default).
    """
    Base.metadata.create_all(bind=engine)
    print("✅  Database tables ensured.")


# ---------------------------------------------------------------------------
# 18. HEALTH-CHECK ENDPOINT
# ---------------------------------------------------------------------------

@app.get("/", tags=["Health"], summary="Health check", include_in_schema=False)
def root():
    """Redirect to the frontend UI."""
    return RedirectResponse(url="/ui")


@app.get("/health", tags=["Health"], summary="Detailed health check")
def health(db: Session = Depends(get_db)):
    """Checks database connectivity in addition to application liveness."""
    try:
        db.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception as exc:
        db_status = f"error: {exc}"
    return {"status": "ok", "database": db_status}


# ---------------------------------------------------------------------------
# 19. ENTRYPOINT  –  run with `python main.py`
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,   # auto-reload on code changes during development
    )
