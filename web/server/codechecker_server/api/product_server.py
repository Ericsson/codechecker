# -------------------------------------------------------------------------
#
#  Part of the CodeChecker project, under the Apache License v2.0 with
#  LLVM Exceptions. See LICENSE for license information.
#  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
#
# -------------------------------------------------------------------------
"""
Handle Thrift requests for the product manager service.
"""


import os
import random


from sqlalchemy.sql.expression import and_
from sqlalchemy import create_engine, exc, text, exists, or_, \
    func, nullslast
from sqlalchemy.engine.url import URL

import codechecker_api.python.shared as codechecker_api_shared
from codechecker_api.python.ProductManagement_v6 import ttypes

from codechecker_common.logger import get_logger
from codechecker_common.util import is_valid_postgresql_db_name

from codechecker_server.profiler import timeit
from codechecker_web.shared import convert

from .. import permissions
from ..database.config_db_model import IDENTIFIER, Product, \
    ProductPermission, ProductRequest
from ..database.database import DBSession, SQLServer, SQLiteDatabase, \
    conv, escape_like
from ..routing import is_valid_product_endpoint

from .thrift_enum_helper import confidentiality_enum, \
        confidentiality_str

LOG = get_logger('server')


def _product_view_permission_names():
    """
    Return the set of product-scope permission names that grant PRODUCT_VIEW,
    transitively, derived from the permission inheritance graph.
    """
    granting = set()
    stack = [permissions.PRODUCT_VIEW]
    while stack:
        perm = stack.pop()
        if perm in granting:
            continue
        granting.add(perm)
        stack.extend(perm.inherited_from)

    # Keep only product-scope permissions: SUPERUSER is injected into every
    # inheritance chain but is system-scope and never matches a
    # permissions_product row.
    return {p.name for p in granting
            if isinstance(p, permissions.ProductPermission)}


def _accessible_product_expr(user_name, user_groups, view_perm_names):
    """
    Build a correlated EXISTS expression that is TRUE for a product row when
    the given user (or one of their groups) holds any product-view-granting
    permission on that product. Name matching is case-insensitive to mirror
    the permission handlers (which compare with func.lower()).
    """
    identity = [and_(ProductPermission.is_group.is_(False),
                     func.lower(ProductPermission.name) == user_name.lower())]
    if user_groups:
        identity.append(and_(
            ProductPermission.is_group.is_(True),
            func.lower(ProductPermission.name).in_(
                [g.lower() for g in user_groups])))

    return exists().where(and_(
        ProductPermission.product_id == Product.id,
        ProductPermission.permission.in_(view_perm_names),
        or_(*identity),
    )).correlate(Product)


# These names are inherited from Thrift stubs.
# pylint: disable=invalid-name
class ThriftProductHandler:
    """
    Connect to database and handle thrift client requests.
    """

    def __init__(self,
                 server,
                 auth_session,
                 config_session,
                 routed_product,
                 package_version):

        self.__server = server
        self.__auth_session = auth_session
        self.__package_version = package_version
        self.__session = config_session
        self.__product = routed_product

        self.__permission_args = {
            'productID': routed_product.id if routed_product else None
        }

    def __require_permission(self, required, args=None):
        """
        Helper method to raise an UNAUTHORIZED exception if the user does not
        have any of the given permissions.
        """

        with DBSession(self.__session) as session:
            if args is None:
                args = dict(self.__permission_args)

            if 'config_db_session' not in args:
                args['config_db_session'] = session

            if not any(permissions.require_permission(
                           perm, args, self.__auth_session,
                           self.__server.manager.is_enabled)
                       for perm in required):
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.UNAUTHORIZED,
                    "You are not authorized to execute this action.")

            return True

    def __administrating(self, args):
        """ True if the current user can administrate the given product. """
        if permissions.require_permission(permissions.SUPERUSER, args,
                                          self.__auth_session,
                                          self.__server.manager.is_enabled):
            return True

        if permissions.require_permission(permissions.PRODUCT_ADMIN, args,
                                          self.__auth_session,
                                          self.__server.manager.is_enabled):
            return True

        return False

    def __get_product(self, session, product):
        """
        Retrieve the product connection object and create a Thrift Product
        object for the given product record in the database.
        """

        server_product = self.__server.get_product(product.endpoint)
        if not server_product:
            LOG.info("Product '%s' was found in the configuration "
                     "database but no database connection was "
                     "present. Mounting analysis run database...",
                     product.endpoint)
            self.__server.add_product(product)
            server_product = self.__server.get_product(product.endpoint)

        descr = convert.to_b64(product.description) \
            if product.description else None

        args = {'config_db_session': session,
                'productID': product.id}

        has_product_permission = permissions.require_permission(
            permissions.PRODUCT_VIEW, args, self.__auth_session,
            self.__server.manager.is_enabled)
        has_global_permission = permissions.require_permission(
            permissions.PERMISSION_VIEW, args, self.__auth_session,
            self.__server.manager.is_enabled)
        has_access_permission = has_product_permission or has_global_permission

        admin_perm_name = permissions.PRODUCT_ADMIN.name
        admins = session.query(ProductPermission). \
            filter(and_(ProductPermission.permission == admin_perm_name,
                        ProductPermission.product_id == product.id)) \
            .all()

        connected = server_product.db_status ==\
            codechecker_api_shared.ttypes.DBStatus.OK

        latest_storage_date = str(product.latest_storage_date) \
            if product.latest_storage_date else None

        if product.confidentiality is None:
            confidentiality = ttypes.Confidentiality.CONFIDENTIAL
        else:
            confidentiality = \
                    confidentiality_enum(product.confidentiality)

        report_limit = product.report_limit

        return server_product, ttypes.Product(
            id=product.id,
            endpoint=product.endpoint,
            displayedName_b64=convert.to_b64(product.display_name),
            description_b64=descr,
            runCount=product.num_of_runs,
            latestStoreToProduct=latest_storage_date,
            connected=connected,
            accessible=has_access_permission,
            administrating=self.__administrating(args),
            databaseStatus=server_product.db_status,
            admins=[admin.name for admin in admins],
            confidentiality=confidentiality,
            reportLimit=report_limit)

    @timeit
    def getPackageVersion(self):
        return self.__package_version

    @timeit
    def isAdministratorOfAnyProduct(self):
        with DBSession(self.__session) as session:
            prods = session.query(Product).all()

            for prod in prods:
                args = {'config_db_session': session,
                        'productID': prod.id}
                if permissions.require_permission(
                        permissions.PRODUCT_ADMIN,
                        args, self.__auth_session,
                        self.__server.manager.is_enabled):
                    return True

            return False

    @timeit
    def getProducts(self, product_endpoint_filter, product_name_filter,
                    limit, offset, sorting_mode=None):
        """
        Get the list of products configured on the server.

        The result set is ordered on the server according to `sorting_mode`
        (defaults to ACCESSRIGHT) over the whole filtered set *before*
        pagination is applied, so that e.g. products accessible to the current
        user surface on the first page rather than only being reordered within
        the current page.
        """
        if sorting_mode is None:
            sorting_mode = ttypes.ProductSortMode.ACCESSRIGHT

        result = []

        with DBSession(self.__session) as session:
            prods = session.query(Product)

            num_all_products = prods.count()  # prods get filtered later.
            if num_all_products < self.__server.num_products:
                # It can happen that a product gets removed from the
                # configuration database from a different server that uses the
                # same configuration database. In this case, the product is
                # no longer valid, yet the current server keeps a connection
                # object up.
                LOG.info("%d products were removed but server is still "
                         "connected to them. Disconnecting these...",
                         self.__server.num_products - num_all_products)

                endpoints = [e for (e,) in session.query(Product.endpoint)]
                self.__server.remove_products_except(endpoints)

            prods = self.__filter_products(
                prods=prods,
                product_endpoint_filter=product_endpoint_filter,
                product_name_filter=product_name_filter
                )

            prods = prods.order_by(*self.__product_order(session,
                                                         sorting_mode))

            if limit is not None or offset is not None:
                prods = prods.offset(offset).limit(limit)

            for prod in prods.all():
                _, ret = self.__get_product(session, prod)
                result.append(ret)

            return result

    def __product_order(self, session, sorting_mode):
        """
        Build the ORDER BY key list for the requested product sort mode.
        Every mode ends with Product.id as a deterministic tie-breaker so that
        pagination cannot repeat or skip rows across pages when the primary
        sort key has ties.
        """
        Mode = ttypes.ProductSortMode
        tie = Product.id.asc()

        if sorting_mode == Mode.NAMES_ASC:
            return [func.lower(Product.display_name).asc(), tie]
        elif sorting_mode == Mode.NAMES_DESC:
            return [func.lower(Product.display_name).desc(), tie]
        elif sorting_mode == Mode.RUNS_ASC:
            return [Product.num_of_runs.asc(), tie]
        elif sorting_mode == Mode.RUNS_DESC:
            return [Product.num_of_runs.desc(), tie]
        elif sorting_mode == Mode.LATEST_STORE_ASC:
            return [nullslast(Product.latest_storage_date.asc()), tie]
        elif sorting_mode == Mode.LATEST_STORE_DESC:
            return [nullslast(Product.latest_storage_date.desc()), tie]
        else:  # ACCESSRIGHT (default)
            return self.__accessright_order(session, tie)

    def __accessright_order(self, session, tie):
        """
        Order key for ACCESSRIGHT: products the current user can access come
        first, then the id tie-breaker.

        The per-product access check is expressed as an SQL EXISTS over the
        product-permission table so the ordering happens in the database. The
        request-level "sees everything" cases (auth disabled, SUPERUSER, global
        PERMISSION_VIEW) are short-circuited in Python -- in those cases every
        product is accessible, so accessibility drops out and we order by name.

        This mirrors the previous client-side default: accessible products
        first, then alphabetically by display name, with the product id as a
        deterministic tie-breaker for pagination.
        """
        name = func.lower(Product.display_name).asc()
        is_enabled = self.__server.manager.is_enabled
        sys_args = {'config_db_session': session}

        everything_visible = (
            not is_enabled
            or self.__auth_session is None
            or permissions.require_permission(
                permissions.SUPERUSER, sys_args,
                self.__auth_session, is_enabled)
            or permissions.require_permission(
                permissions.PERMISSION_VIEW, sys_args,
                self.__auth_session, is_enabled))

        if everything_visible:
            return [name, tie]

        accessible = _accessible_product_expr(
            self.__auth_session.user,
            self.__auth_session.groups,
            _product_view_permission_names())

        # Booleans sort False < True, so .desc() puts accessible rows first.
        return [accessible.desc(), name, tie]

    @timeit
    def getCurrentProduct(self):
        """
        Return information about the current product.

        The request MUST be routed as /product-name/ProductService!
        """

        if not self.__product:
            msg = "Requested current product from ProductService but the " \
                  "request came through the main endpoint."
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.IOERROR,
                msg)

        with DBSession(self.__session) as session:
            prod = session.get(Product, self.__product.id)

            if not prod:
                msg = "The product requested has been disconnected from the " \
                      "server."
                LOG.error(msg)
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.IOERROR,
                    msg)

            _, ret = self.__get_product(session, prod)
            LOG.debug(ret)
            return ret

    @timeit
    def getProductCount(self, product_endpoint_filter, product_name_filter):
        """
        Get the number of products matching the given filters, or the total
        number of products when no filter is given.
        """
        with DBSession(self.__session) as session:
            return self.__filter_products(session.query(Product),
                                          product_endpoint_filter,
                                          product_name_filter).count()

    @staticmethod
    def __filter_products(prods, product_endpoint_filter, product_name_filter):
        """
        Apply the filters shared by getProducts() and getProductCount().
        Both must filter identically, otherwise the page count shown in the
        UI will not match the rows the client can actually fetch.
        """
        if product_endpoint_filter:
            prods = prods.filter(Product.endpoint.ilike(
                conv(escape_like(product_endpoint_filter, '\\')),
                escape='\\'))

        if product_name_filter:
            prods = prods.filter(Product.display_name.ilike(
                conv(escape_like(product_name_filter, '\\')),
                escape='\\'))

        return prods

    @timeit
    def getDefaultProductConnection(self):
        """
        Get the default database connection settings for new products from
        the server configuration file --- WITHOUT ANY DB PASSWORD.
        """
        # Only super users can add products, so only they need the defaults.
        # The defaults may contain internal information (e.g. the database
        # host), so they are not exposed to other users.
        self.__require_permission([permissions.SUPERUSER])

        defaults = self.__server.manager.get_product_default_connection()

        username = defaults.get("username")

        return ttypes.DatabaseConnection(
            engine=defaults.get("engine"),
            host=defaults.get("host"),
            port=defaults.get("port"),
            username_b64=convert.to_b64(username) if username else None)

    @timeit
    def getProductConfiguration(self, product_id):
        """
        Get the product configuration --- WITHOUT THE DB PASSWORD --- of the
        given product.
        """
        self.__require_permission([
            permissions.PRODUCT_VIEW,
            permissions.PERMISSION_VIEW
        ], {'productID': product_id})

        with DBSession(self.__session) as session:
            product = session.get(Product, product_id)
            if product is None:
                msg = f"Product with ID {product_id} does not exist!"
                LOG.error(msg)

                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE, msg)

            # Put together the database connection's descriptor.
            args = SQLServer.connection_string_to_args(product.connection)
            if args['postgresql']:
                db_engine = 'postgresql'
                db_host = args['dbaddress']
                db_port = args['dbport']
                db_user = args['dbusername']
                db_name = args['dbname']
            else:
                db_engine = 'sqlite'
                db_host = ""
                db_port = 0
                db_user = ""
                # Strip the config directory from the path, to allow for
                # easier editing
                config_dir = \
                    os.path.normpath(self.__server.workspace_directory) + "/"
                if args['sqlite'].startswith(config_dir):
                    db_name = args['sqlite'][len(config_dir):]
                else:
                    db_name = args['sqlite']

            dbc = ttypes.DatabaseConnection(
                engine=db_engine,
                host=db_host,
                port=db_port,
                username_b64=convert.to_b64(db_user),
                # DO NOT TRANSPORT PASSWORD BACK TO THE USER!
                database=db_name)

            # Put together the product configuration.
            descr = convert.to_b64(product.description) \
                if product.description else None

            is_review_status_change_disabled = \
                product.is_review_status_change_disabled

            if product.confidentiality is None:
                confidentiality = ttypes.Confidentiality.CONFIDENTIAL
            else:
                confidentiality = \
                        confidentiality_enum(product.confidentiality)

            prod = ttypes.ProductConfiguration(
                id=product.id,
                endpoint=product.endpoint,
                displayedName_b64=convert.to_b64(product.display_name),
                description_b64=descr,
                connection=dbc,
                runLimit=product.run_limit,
                reportLimit=product.report_limit,
                isReviewStatusChangeDisabled=is_review_status_change_disabled,
                confidentiality=confidentiality)

            return prod

    @timeit
    def __create_product_database(self, product):
        """
        Creates a database for the given product,
        to assist addProduct() function that connects to
        an already existing database.
        """

        product_info = product.connection
        if product_info.engine == 'sqlite':
            LOG.info("Using SQLite engine, skipping database creation")
            return True

        db_host = product_info.host
        db_engine = product_info.engine
        db_port = int(product_info.port)
        db_user = convert.from_b64(product_info.username_b64)
        db_pass = convert.from_b64(product_info.password_b64)
        db_name = product_info.database

        engine_url = URL.create(
            drivername=db_engine,
            username=db_user,
            password=db_pass,
            host=db_host,
            port=db_port,
            database='postgres'
        )
        engine = create_engine(engine_url)
        try:
            with engine.connect() as conn:
                conn.execute(text("commit"))
                LOG.info("Creating database '%s'", db_name)
                quoted_db_name = engine.dialect.identifier_preparer \
                    .quote_identifier(db_name)
                conn.execute(
                    text(f"CREATE DATABASE {quoted_db_name}"))
                conn.close()
        except exc.ProgrammingError as e:
            LOG.error("ProgrammingError occurred: %s", str(e))
            if "already exists" in str(e):
                LOG.error("Database '%s' already exists", db_name)
                return False
            else:
                LOG.error("Error occurred while creating database: %s", str(e))
                return False
        except exc.SQLAlchemyError as e:
            LOG.error("SQLAlchemyError occurred: %s", str(e))
            return False
        finally:
            engine.dispose()

        return True

    @timeit
    def addProduct(self, product):
        """
        Add the given product to the products configured by the server.
        """
        self.__require_permission([permissions.SUPERUSER])

        session = None
        LOG.info("User requested add product '%s'", product.endpoint)

        if not is_valid_product_endpoint(product.endpoint):
            msg = "The specified endpoint is invalid."
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                msg)

        dbc = product.connection
        if not dbc:
            msg = "Product cannot be added without a database configuration!"
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                msg)

        if dbc.engine == 'postgresql' \
                and not is_valid_postgresql_db_name(dbc.database):
            msg = (
                f"The specified PostgreSQL database name "
                f"'{dbc.database}' contains characters that are "
                "not allowed (quotes, semicolons, whitespace, or "
                "control characters), or is empty, or exceeds "
                "PostgreSQL's 63-byte identifier limit.")
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                msg)

        if self.__server.get_product(product.endpoint):
            msg = \
                f"A product endpoint '/{product.endpoint}' is already " \
                "configured!"
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                msg)

        # SQLite-backed databases live directly in the workspace directory,
        # so only a bare filename is accepted.
        if dbc.engine == 'sqlite' and os.path.split(dbc.database)[0] != '':
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                "SQLite database must be given by filename only!")

        # Check if the database is already in use by another product.
        db_in_use = self.__server.is_database_used(product)
        if db_in_use:
            LOG.error("Database '%s' is already in use by another product!",
                      product.connection.database)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                "Database is already in use by another product!")

        # Add database before letting product connect to it
        if self.__create_product_database(product):
            LOG.info("Database '%s' created successfully.",
                     product.connection.database)

        # Some values come encoded as Base64, decode these.
        displayed_name = convert.from_b64(product.displayedName_b64) \
            if product.displayedName_b64 else product.endpoint
        description = convert.from_b64(product.description_b64) \
            if product.description_b64 else None

        # Transform arguments into a database connection string.
        if dbc.engine == 'postgresql':
            dbuser = "codechecker"
            dbpass = ""
            if dbc.username_b64 and dbc.username_b64 != '':
                dbuser = convert.from_b64(dbc.username_b64)
            if dbc.password_b64 and dbc.password_b64 != '':
                dbpass = convert.from_b64(dbc.password_b64)

            conn_str_args = {'postgresql': True,
                             'sqlite': False,
                             'dbaddress': dbc.host,
                             'dbport': dbc.port,
                             'dbusername': dbuser,
                             'dbpassword': dbpass,
                             'dbname': dbc.database}
            conn_str = SQLServer \
                .from_cmdline_args(conn_str_args, product.endpoint,
                                   IDENTIFIER, None) \
                .get_connection_string()
        elif dbc.engine == 'sqlite':
            # Built directly (bypassing from_cmdline_args) so the relative
            # path is preserved instead of being resolved against the
            # server process's current working directory.
            conn_str = SQLiteDatabase(
                product.endpoint, dbc.database, IDENTIFIER, None) \
                .get_connection_string()
        else:
            msg = f"Database engine '{dbc.engine}' unknown!"
            LOG.error(msg)
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                msg)

        is_rws_change_disabled = product.isReviewStatusChangeDisabled

        confidentiality = confidentiality_str(product.confidentiality)

        # Create the product's entity in the database.
        with DBSession(self.__session) as session:
            orm_prod = Product(
                endpoint=product.endpoint,
                conn_str=conn_str,
                name=displayed_name,
                description=description,
                run_limit=product.runLimit,
                report_limit=product.reportLimit,
                is_review_status_change_disabled=is_rws_change_disabled,
                confidentiality=confidentiality)

            LOG.debug("Attempting database connection to new product...")

            # Connect and create the database schema.
            self.__server.add_product(orm_prod, init_db=True)
            connection_wrapper = self.__server.get_product(product.endpoint)

            if connection_wrapper is None:
                err_msg = "Failed to add product."
                if dbc.engine == 'sqlite':
                    err_msg += " The SQLite database file must be under the " \
                               "server workspace directory."
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                    err_msg)

            if connection_wrapper.last_connection_failure:
                msg = \
                    f"The configured connection for '/{product.endpoint}' " \
                    f"failed: {connection_wrapper.last_connection_failure}"
                LOG.error(msg)

                self.__server.remove_product(product.endpoint)

                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.IOERROR, msg)

            LOG.debug("Product database successfully connected to.")
            session.add(orm_prod)
            session.flush()

            # Create the default permissions for the product
            permissions.initialise_defaults('PRODUCT', {
                'config_db_session': session,
                'productID': orm_prod.id
            })
            session.commit()
            LOG.debug("Product configuration added to database successfully.")

            # The orm_prod object above is not bound to the database as it
            # was just created. We use the actual database-backed configuration
            # entry to handle connections, so a "reconnect" is issued here.
            self.__server.remove_product(product.endpoint)

            orm_prod = session.query(Product) \
                .filter(Product.endpoint == product.endpoint).one()
            self.__server.add_product(orm_prod)

            LOG.debug("Product database connected and ready to serve.")
            return True

    @timeit
    def editProduct(self, product_id, new_config):
        """
        Edit the given product's properties to the one specified by
        new_configuration.
        """
        with DBSession(self.__session) as session:
            product = session.get(Product, product_id)
            if product is None:
                msg = f"Product with ID {product_id} does not exist!"
                LOG.error(msg)
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE, msg)

            # Editing the metadata of the product, such as display name and
            # description is available for product admins.

            # Because this query doesn't come through a product endpoint,
            # __init__ sets the value in the extra_args to None.
            self.__permission_args['productID'] = product.id
            self.__require_permission([permissions.PRODUCT_ADMIN])

            LOG.info("User requested edit product '%s'",
                     product.endpoint)

            dbc = new_config.connection
            if not dbc:
                msg = "Product's database configuration cannot be removed!"
                LOG.error(msg)
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.GENERAL, msg)

            if new_config.endpoint != product.endpoint:
                if not is_valid_product_endpoint(new_config.endpoint):
                    msg = "The endpoint to move the product to is invalid."
                    LOG.error(msg)
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.GENERAL, msg)

                if self.__server.get_product(new_config.endpoint):
                    msg = f"A product endpoint '/{product.endpoint}' is " \
                          f"already configured!"
                    LOG.error(msg)
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.GENERAL, msg)

                LOG.info("User renamed product '%s' to '%s'",
                         product.endpoint, new_config.endpoint)

            # SQLite-backed databases live directly in the workspace
            # directory, so only a bare filename is accepted. Old absolute
            # paths are preserved as is, if they are unchanged.

            old_args = SQLServer.connection_string_to_args(product.connection)
            if dbc.engine == 'sqlite':
                # Old products may still have an absolute path stored from
                # before relative paths were introduced. Normalize it the
                # same way toProduct() does when exposing it to clients, so
                # an unchanged path is correctly detected as unchanged.
                old_sqlite_path = old_args.get('sqlite')
                if old_sqlite_path and os.path.isabs(old_sqlite_path):
                    config_dir = os.path.normpath(
                        self.__server.workspace_directory) + "/"
                    if old_sqlite_path.startswith(config_dir):
                        old_sqlite_path = \
                            old_sqlite_path[len(config_dir):]

                if dbc.database != old_sqlite_path and \
                        os.path.split(dbc.database)[0] != '':
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                        "SQLite database must be given by filename only!")

            # Some values come encoded as Base64, decode these.
            displayed_name = convert.from_b64(new_config.displayedName_b64) \
                if new_config.displayedName_b64 \
                else new_config.endpoint
            description = convert.from_b64(new_config.description_b64) \
                if new_config.description_b64 else None

            confidentiality = confidentiality_str(new_config.confidentiality)

            # Transform arguments into a database connection string.
            if dbc.engine == 'postgresql':
                dbuser = "codechecker"
                if dbc.username_b64 and dbc.username_b64 != '':
                    dbuser = convert.from_b64(dbc.username_b64)

                old_connection_args = SQLServer.connection_string_to_args(
                        product.connection)
                if dbc.password_b64 and dbc.password_b64 != '':
                    dbpass = convert.from_b64(dbc.password_b64)
                elif 'dbpassword' in old_connection_args:
                    # The password was not changed. Retrieving from old
                    # configuration -- if the old configuration contained such!
                    dbpass = old_connection_args['dbpassword']
                else:
                    dbpass = None

                conn_str_args = {'postgresql': True,
                                 'sqlite': False,
                                 'dbaddress': dbc.host,
                                 'dbport': dbc.port,
                                 'dbusername': dbuser,
                                 'dbpassword': dbpass,
                                 'dbname': dbc.database}
                conn_str = SQLServer \
                    .from_cmdline_args(conn_str_args, product.endpoint,
                                       IDENTIFIER, None) \
                    .get_connection_string()
            elif dbc.engine == 'sqlite':
                # Built directly (bypassing from_cmdline_args) so the
                # relative path is preserved instead of being resolved
                # against the server process's current working directory.
                conn_str = SQLiteDatabase(
                    product.endpoint, dbc.database, IDENTIFIER, None) \
                    .get_connection_string()
            else:
                msg = f"Database engine '{dbc.engine}' unknown!"
                LOG.error(msg)
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                    msg)

            # If endpoint or database arguments change, the product
            # configuration has changed so severely, that it needs
            # to be reconnected. Resolve SQLite paths to their absolute
            # form first, so a merely different (relative vs. legacy
            # absolute) representation of the same path isn't seen as
            # a change.
            old_connection_resolved = SQLServer.resolve_sqlite_relative_path(
                product.connection, self.__server.workspace_directory)
            new_connection_resolved = SQLServer.resolve_sqlite_relative_path(
                conn_str, self.__server.workspace_directory)
            product_needs_reconnect = \
                product.endpoint != new_config.endpoint or \
                old_connection_resolved != new_connection_resolved
            old_endpoint = product.endpoint

            if product_needs_reconnect:
                # Changing values that alter connection-specific data
                # should only be available for superusers!
                self.__require_permission([permissions.SUPERUSER])

                # Test if the new database settings are correct or not.
                dummy_endpoint = new_config.endpoint + '_' + ''.join(
                    random.sample(new_config.endpoint,
                                  min(len(new_config.endpoint), 5)))
                dummy_prod = Product(
                    endpoint=dummy_endpoint,
                    conn_str=conn_str,
                    name=displayed_name,
                    description=description)

                LOG.debug("Attempting database connection with new "
                          "settings...")

                # Connect and create the database schema.
                self.__server.add_product(dummy_prod)
                LOG.debug("Product database successfully connected to.")

                connection_wrapper = self.__server.get_product(dummy_endpoint)

                if connection_wrapper is None:
                    err_msg = "Failed to edit product."
                    if dbc.engine == 'sqlite':
                        err_msg += " The SQLite database file must be under " \
                                   "the server workspace directory."

                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                        err_msg)

                if connection_wrapper.last_connection_failure:
                    msg = \
                        f"The configured connection for " \
                        f"'/{new_config.endpoint}' failed: " \
                        f"{connection_wrapper.last_connection_failure}"
                    LOG.error(msg)

                    self.__server.remove_product(dummy_endpoint)

                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.IOERROR, msg)

                # The orm_prod object above is not bound to the database as it
                # was just created. We use the actual database-backed
                # configuration entry to handle connections, so a "reconnect"
                # is issued later.
                self.__server.remove_product(dummy_endpoint)

            # Update the settings in the database.
            product.endpoint = new_config.endpoint
            product.run_limit = new_config.runLimit
            product.report_limit = new_config.reportLimit
            product.is_review_status_change_disabled = \
                new_config.isReviewStatusChangeDisabled
            product.connection = conn_str
            product.display_name = displayed_name
            product.description = description
            product.confidentiality = confidentiality

            session.commit()
            LOG.info("Product configuration edited and saved successfully.")

            if product_needs_reconnect:
                product = session.get(Product, product_id)
                LOG.info("Product change requires database reconnection...")

                LOG.debug("Disconnecting...")
                try:
                    # Because of the process pool it is possible that in the
                    # local cache of the current process the product with the
                    # old endpoint is not found and it will raise an exception.
                    self.__server.remove_product(old_endpoint)
                except ValueError:
                    pass

                LOG.debug("Connecting new settings...")
                self.__server.add_product(product)

                LOG.info("Product reconnected successfully.")

            return True

    @timeit
    def removeProduct(self, product_id):
        """
        Disconnect the product specified by the ID from the server.
        """
        self.__require_permission([permissions.SUPERUSER])

        with DBSession(self.__session) as session:
            product = session.get(Product, product_id)
            if product is None:
                msg = f"Product with ID {product_id} does not exist!"
                LOG.error(msg)

                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE, msg)

            LOG.info("User requested to remove product '%s'", product.endpoint)
            self.__server.remove_product(product.endpoint)

            session.delete(product)
            session.commit()
            return True

    def __current_user_name(self):
        if self.__auth_session and self.__auth_session.user:
            return self.__auth_session.user
        return "Anonymous"

    @timeit
    def requestProduct(self, contact_email, endpoint, request_type):
        """
        Submit a request for creating a new product or removing an existing
        one. Any logged-in user can submit; removal requests require
        PRODUCT_ADMIN (or SUPERUSER) on the target product.
        """
        if self.__server.manager.is_enabled and (
            not self.__auth_session or not self.__auth_session.user
        ):
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.UNAUTHORIZED,
                "You must be logged in to submit a product request.")

        user_name = self.__current_user_name()
        email = (contact_email or "").strip()
        if not email or "@" not in email:
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                "A valid contact email is required.")

        type_map = {
            ttypes.ProductRequestType.NEW_PRODUCT: 'NEW_PRODUCT',
            ttypes.ProductRequestType.PRODUCT_REMOVAL: 'PRODUCT_REMOVAL',
        }
        request_type_str = type_map.get(request_type)
        if request_type_str is None:
            raise codechecker_api_shared.ttypes.RequestFailed(
                codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                "Invalid product request type.")

        target_endpoint = (endpoint or "").strip()

        with DBSession(self.__session) as session:
            if request_type_str == 'NEW_PRODUCT':
                if not is_valid_product_endpoint(target_endpoint):
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                        "The specified endpoint is invalid.")
                if session.query(Product).filter(
                        Product.endpoint == target_endpoint).first():
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                        f"A product endpoint '/{target_endpoint}' is already "
                        "configured!")
            else:
                product = session.query(Product).filter(
                    Product.endpoint == target_endpoint).first()
                if product is None:
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                        f"Product '/{target_endpoint}' does not exist!")
                # Non-product-admins must be rejected immediately without
                # recording the request in the database.
                self.__require_permission(
                    [permissions.PRODUCT_ADMIN, permissions.SUPERUSER],
                    {'config_db_session': session, 'productID': product.id})

            req = ProductRequest(
                user_name=user_name,
                contact_email=email,
                endpoint=target_endpoint,
                request_type=request_type_str,
            )
            session.add(req)
            session.commit()
            return req.id

    @timeit
    def getProductRequests(self):
        """
        Return all product creation/removal requests for SUPERUSER review.
        """
        self.__require_permission([permissions.SUPERUSER])

        type_enum = {
            'NEW_PRODUCT': ttypes.ProductRequestType.NEW_PRODUCT,
            'PRODUCT_REMOVAL': ttypes.ProductRequestType.PRODUCT_REMOVAL,
        }
        status_enum = {
            'NEW': ttypes.ProductRequestStatus.NEW,
            'APPROVED': ttypes.ProductRequestStatus.APPROVED,
            'REJECTED': ttypes.ProductRequestStatus.REJECTED,
        }

        with DBSession(self.__session) as session:
            rows = session.query(ProductRequest).order_by(
                ProductRequest.request_date.desc(),
                ProductRequest.id.desc()
            ).all()
            return [
                ttypes.ProductRequest(
                    id=row.id,
                    userName=row.user_name,
                    contactEmail=row.contact_email,
                    endpoint=row.endpoint,
                    requestType=type_enum[row.request_type],
                    status=status_enum[row.status],
                    approver=row.approver,
                    requestDate=row.request_date.isoformat(),
                )
                for row in rows
            ]

    @timeit
    def approveProductRequest(self, request_id):
        """
        Approve a pending product request and immediately create or remove
        the target product.
        """
        self.__require_permission([permissions.SUPERUSER])
        approver = self.__current_user_name()

        with DBSession(self.__session) as session:
            req = session.get(ProductRequest, request_id)
            if req is None:
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                    f"Product request {request_id} does not exist!")
            if req.status != 'NEW':
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                    f"Product request {request_id} has already been "
                    f"{req.status.lower()}!")

            endpoint = req.endpoint
            request_type = req.request_type
            requester = req.user_name

        if request_type == 'NEW_PRODUCT':
            defaults = self.__server.manager.get_product_default_connection()
            engine = defaults.get("engine") or "sqlite"
            if engine == "postgresql":
                username = defaults.get("username")
                dbc = ttypes.DatabaseConnection(
                    engine="postgresql",
                    host=defaults.get("host") or "localhost",
                    port=defaults.get("port") or 5432,
                    username_b64=convert.to_b64(username)
                    if username else None,
                    database=endpoint,
                )
            else:
                dbc = ttypes.DatabaseConnection(
                    engine="sqlite",
                    host="",
                    port=0,
                    username_b64="",
                    database=f"{endpoint}.sqlite",
                )

            prod_cfg = ttypes.ProductConfiguration(
                endpoint=endpoint,
                displayedName_b64=convert.to_b64(endpoint),
                connection=dbc,
            )
            self.addProduct(prod_cfg)

            if requester and requester not in ("Anonymous", "*"):
                with DBSession(self.__session) as session:
                    new_prod = session.query(Product).filter(
                        Product.endpoint == endpoint).one()
                    admin_handler = permissions.handler_from_scope_params(
                        permissions.PRODUCT_ADMIN,
                        {
                            'config_db_session': session,
                            'productID': new_prod.id,
                        })
                    admin_handler.add_permission(
                        requester, is_group=False, user_name=approver)
                    session.commit()
        else:
            with DBSession(self.__session) as session:
                product = session.query(Product).filter(
                    Product.endpoint == endpoint).first()
                if product is None:
                    raise codechecker_api_shared.ttypes.RequestFailed(
                        codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                        f"Product '/{endpoint}' does not exist!")
                product_id = product.id
            self.removeProduct(product_id)

        with DBSession(self.__session) as session:
            req = session.get(ProductRequest, request_id)
            req.status = 'APPROVED'
            req.approver = approver
            session.commit()
            return True

    @timeit
    def rejectProductRequest(self, request_id):
        """
        Reject a pending product request.
        """
        self.__require_permission([permissions.SUPERUSER])
        approver = self.__current_user_name()

        with DBSession(self.__session) as session:
            req = session.get(ProductRequest, request_id)
            if req is None:
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.DATABASE,
                    f"Product request {request_id} does not exist!")
            if req.status != 'NEW':
                raise codechecker_api_shared.ttypes.RequestFailed(
                    codechecker_api_shared.ttypes.ErrorCode.GENERAL,
                    f"Product request {request_id} has already been "
                    f"{req.status.lower()}!")

            req.status = 'REJECTED'
            req.approver = approver
            session.commit()
            return True
