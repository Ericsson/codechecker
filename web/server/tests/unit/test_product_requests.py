# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------

"""Unit tests for product creation and removal requests (#5100)."""

from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import codechecker_api.python.shared as codechecker_api_shared
from codechecker_api.python.ProductManagement_v6 import ttypes

from codechecker_server import permissions
from codechecker_server.api.product_server import ThriftProductHandler
from codechecker_server.database.config_db_model import (
    Base,
    Product,
    ProductPermission,
    ProductRequest,
    SystemPermission,
)


class _FakeManager:
    def __init__(self, auth_enabled=True, defaults=None):
        self.is_enabled = auth_enabled
        self._defaults = defaults or {}

    def get_product_default_connection(self):
        return dict(self._defaults)


class _FakeServer:
    def __init__(self, auth_enabled=True, defaults=None):
        self.manager = _FakeManager(
            auth_enabled=auth_enabled, defaults=defaults)
        self.products = {}

    def get_product(self, endpoint):
        return self.products.get(endpoint)

    def add_product(self, orm_prod, init_db=False):
        del init_db
        self.products[orm_prod.endpoint] = SimpleNamespace(
            last_connection_failure=None
        )

    def remove_product(self, endpoint):
        self.products.pop(endpoint, None)

    def is_database_used(self, product):
        del product
        return False


def _make_auth_session(user, groups=None, is_root=False):
    return SimpleNamespace(
        user=user,
        groups=groups or [],
        is_root=is_root,
        is_alive=True,
    )


class ProductRequestsTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)

        # Seed a SUPERUSER ('root') and a normal product admin ('alice').
        with self.session_factory() as session:
            session.add(SystemPermission('SUPERUSER', 'root', False))
            existing = Product(
                'existing_prod', 'sqlite_step://existing_prod.sqlite',
                'Existing Product')
            session.add(existing)
            session.flush()
            session.add(ProductPermission(
                'PRODUCT_ADMIN', existing.id, 'alice', False))
            session.commit()
            self.existing_id = existing.id

        self.server = _FakeServer(auth_enabled=True)
        self.server.products['existing_prod'] = SimpleNamespace(
            last_connection_failure=None)

    def tearDown(self):
        self.engine.dispose()

    def _handler(self, user, is_root=False):
        return ThriftProductHandler(
            self.server,
            _make_auth_session(user, is_root=is_root) if user else None,
            self.session_factory,
            None,
            '6.29.0',
        )

    def test_alembic_migration_creates_requests_table(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'config.sqlite')
            cfg_dir = os.path.abspath(os.path.join(
                os.path.dirname(__file__),
                '..', '..', 'codechecker_server', 'migrations', 'config'
            ))
            alembic_cfg = Config()
            alembic_cfg.set_main_option('script_location', cfg_dir)
            alembic_cfg.set_main_option(
                'sqlalchemy.url', f'sqlite:///{db_path}')

            command.upgrade(alembic_cfg, 'head')

            mig_engine = create_engine(f'sqlite:///{db_path}')
            try:
                cols = {
                    c['name']
                    for c in inspect(mig_engine).get_columns('requests')
                }
                self.assertEqual(cols, {
                    'id', 'user_name', 'contact_email', 'endpoint',
                    'request_type', 'status', 'approver', 'request_date',
                })
            finally:
                mig_engine.dispose()

    def test_request_new_product_sets_server_user_and_defaults(self):
        handler = self._handler('bob')
        req_id = handler.requestProduct(
            'bob@example.com',
            'new_prod',
            ttypes.ProductRequestType.NEW_PRODUCT,
        )

        with self.session_factory() as session:
            row = session.get(ProductRequest, req_id)
            self.assertIsNotNone(row)
            self.assertEqual(row.user_name, 'bob')
            self.assertEqual(row.contact_email, 'bob@example.com')
            self.assertEqual(row.endpoint, 'new_prod')
            self.assertEqual(row.request_type, 'NEW_PRODUCT')
            self.assertEqual(row.status, 'NEW')
            self.assertIsNone(row.approver)
            self.assertIsInstance(row.request_date, datetime)

    def test_request_new_product_rejects_invalid_and_duplicate_endpoint(self):
        handler = self._handler('bob')
        with self.assertRaises(codechecker_api_shared.ttypes.RequestFailed):
            handler.requestProduct(
                'bob@example.com',
                'bad endpoint',
                ttypes.ProductRequestType.NEW_PRODUCT,
            )
        with self.assertRaises(codechecker_api_shared.ttypes.RequestFailed):
            handler.requestProduct(
                'bob@example.com',
                'existing_prod',
                ttypes.ProductRequestType.NEW_PRODUCT,
            )

    def test_request_removal_rejects_non_admin_without_saving(self):
        handler = self._handler('bob')
        with self.assertRaises(
                codechecker_api_shared.ttypes.RequestFailed) as ctx:
            handler.requestProduct(
                'bob@example.com',
                'existing_prod',
                ttypes.ProductRequestType.PRODUCT_REMOVAL,
            )
        self.assertEqual(
            ctx.exception.errorCode,
            codechecker_api_shared.ttypes.ErrorCode.UNAUTHORIZED,
        )
        with self.session_factory() as session:
            self.assertEqual(session.query(ProductRequest).count(), 0)

    def test_request_removal_allows_product_admin(self):
        handler = self._handler('alice')
        req_id = handler.requestProduct(
            'alice@example.com',
            'existing_prod',
            ttypes.ProductRequestType.PRODUCT_REMOVAL,
        )
        with self.session_factory() as session:
            row = session.get(ProductRequest, req_id)
            self.assertEqual(row.user_name, 'alice')
            self.assertEqual(row.request_type, 'PRODUCT_REMOVAL')
            self.assertEqual(row.status, 'NEW')

    def test_approve_new_product_creates_product_and_grants_admin(self):
        req_id = self._handler('bob').requestProduct(
            'bob@example.com',
            'bob_prod',
            ttypes.ProductRequestType.NEW_PRODUCT,
        )

        root_handler = self._handler('root', is_root=True)
        with patch.object(
            ThriftProductHandler, 'addProduct', autospec=True
        ) as mock_add:
            def _fake_add(self_handler, prod_cfg):
                del self_handler
                with self.session_factory() as session:
                    p = Product(
                        prod_cfg.endpoint,
                        f'sqlite_step://{prod_cfg.endpoint}.sqlite',
                        prod_cfg.endpoint,
                    )
                    session.add(p)
                    session.commit()
                return True

            mock_add.side_effect = _fake_add
            self.assertTrue(root_handler.approveProductRequest(req_id))

        with self.session_factory() as session:
            row = session.get(ProductRequest, req_id)
            self.assertEqual(row.status, 'APPROVED')
            self.assertEqual(row.approver, 'root')

            prod = session.query(Product).filter(
                Product.endpoint == 'bob_prod').one()
            admin_perm = session.query(ProductPermission).filter(
                ProductPermission.product_id == prod.id,
                ProductPermission.permission == permissions.PRODUCT_ADMIN.name,
                ProductPermission.name == 'bob',
            ).first()
            self.assertIsNotNone(admin_perm)

    def test_approve_removal_and_reject_flow(self):
        req_del = self._handler('alice').requestProduct(
            'alice@example.com',
            'existing_prod',
            ttypes.ProductRequestType.PRODUCT_REMOVAL,
        )
        req_rej = self._handler('bob').requestProduct(
            'bob@example.com',
            'rejected_prod',
            ttypes.ProductRequestType.NEW_PRODUCT,
        )

        root_handler = self._handler('root', is_root=True)
        self.assertTrue(root_handler.approveProductRequest(req_del))
        self.assertTrue(root_handler.rejectProductRequest(req_rej))

        # Cannot approve/reject an already resolved request.
        with self.assertRaises(codechecker_api_shared.ttypes.RequestFailed):
            root_handler.approveProductRequest(req_rej)

        items = root_handler.getProductRequests()
        self.assertEqual(len(items), 2)
        by_id = {item.id: item for item in items}
        self.assertEqual(
            by_id[req_del].status, ttypes.ProductRequestStatus.APPROVED)
        self.assertEqual(by_id[req_del].approver, 'root')
        self.assertEqual(
            by_id[req_rej].status, ttypes.ProductRequestStatus.REJECTED)
        self.assertEqual(by_id[req_rej].approver, 'root')
