// -------------------------------------------------------------------------
//  Part of the CodeChecker project, under the Apache License v2.0 with
//  LLVM Exceptions. See LICENSE for license information.
//  SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
// -------------------------------------------------------------------------

include "shared.thrift"

namespace py codechecker_api.python.ProductManagement_v6
namespace js codeCheckerProductManagement_v6

enum Confidentiality {
  CONFIDENTIAL,
  INTERNAL,
  OPEN
}

struct DatabaseConnection {
  1:          string engine,         // The database engine, such as "sqlite" or "postgresql".
  2:          string host,
  3:          i32    port,
  4:          string username_b64,
  5: optional string password_b64,   // Database password is NOT sent server->client!
  6:          string database        // SQLite: Database file path; PostgreSQL: Database name
}

/* ProductConfiguration carries administrative data regarding product settings. */
struct ProductConfiguration {
  1:          i64                id,
  2:          string             endpoint,
  3:          string             displayedName_b64,
  4:          string             description_b64,
  5: optional DatabaseConnection connection,
  6:          i64                runLimit,
  7: optional bool               isReviewStatusChangeDisabled,
  8: optional Confidentiality    confidentiality,
  9: optional i64                reportLimit
}
typedef list<ProductConfiguration> ProductConfigurations

/* Product carries data to the end user's product list and tasks. */
struct Product {
  1: i64               id,
  2: string            endpoint,
  3: string            displayedName_b64,
  4: string            description_b64,
  5: bool              connected,                       // True only if database status is OK.
                                                        // !DEPRECATED FLAG databaseStatus is used to get the status of the database.
  6: bool              accessible,                      // Indicates whether the current user can access this product.
  7: bool              administrating,                  // Indicates that the current user can administrate the product.
  8: shared.DBStatus   databaseStatus,  // Indicates the database backend status.
  9: i64               runCount,                        // Number of runs in the product.
  10: string           latestStoreToProduct,            // Latest date from the runs when the run in the product was updated.
  11: i64              runLimit,                        // Number of allowed runs for this product.
  12: list<string>     admins,                          // Administrators of this product.
  13: list<string>     runStoreInProgress,              // List of run names which are in progress.
  14: optional Confidentiality confidentiality,         // Confidentiality classification of the product.
  15: optional i64     reportLimit                      // Maximum number of reports allowed in a run.
}
typedef list<Product> Products

/* Mutually-exclusive ordering modes for the product list. Each mode maps to a
 * single server-side ORDER BY (with the product id as a deterministic
 * tie-breaker), so ordering is applied to the whole set before pagination. */
enum ProductSortMode {
  ACCESSRIGHT,          // Accessible-to-current-user products first (default).
  NAMES_ASC,
  NAMES_DESC,
  RUNS_ASC,
  RUNS_DESC,
  LATEST_STORE_ASC,
  LATEST_STORE_DESC
}

enum ProductRequestType {
  NEW_PRODUCT,
  PRODUCT_REMOVAL
}

enum ProductRequestStatus {
  NEW,
  APPROVED,
  REJECTED
}

struct ProductRequest {
  1:          i64                  id,
  2:          string               userName,
  3:          string               contactEmail,
  4:          string               endpoint,
  5:          ProductRequestType   requestType,
  6:          ProductRequestStatus status,
  7: optional string               approver,
  8:          string               requestDate
}
typedef list<ProductRequest> ProductRequests

service codeCheckerProductService {

  // Returns the CodeChecker version that is running on the server.
  // !DEPRECATED Use ServerInfo API to get the package version.
  string getPackageVersion(),

  // *** Handling of product lists and metadata querying *** //

  // Returns true if the current user is a PRODUCT_ADMIN of any product
  // on the server.
  bool isAdministratorOfAnyProduct()
                                   throws (1: shared.RequestFailed requestError),

  // Get the list of product that matches the display name and endpoint
  // filters specified.
  // PERMISSION: PRODUCT_VIEW
  Products getProducts(1: string productEndpointFilter,
                       2: string productNameFilter,
                       3: optional i64 limit,
                       4: optional i64 offset,
                       5: optional ProductSortMode sortingMode)
                       throws (1: shared.RequestFailed requestError),

  Product getCurrentProduct()
                            throws (1: shared.RequestFailed requestError),

  i64 getProductCount(1: optional string productEndpointFilter,
                      2: optional string productNameFilter)
                      throws (1: shared.RequestFailed requestError),

  // *** Handling the add-modify-remove of registered products *** //

  ProductConfiguration getProductConfiguration(1: i64 productId)
                                               throws (1: shared.RequestFailed requestError),

  // Returns the default database connection settings for new products, as
  // set in the "product_defaults" section of the server configuration file.
  // Fields which are not configured are left unset. The password is never
  // part of the returned value.
  // PERMISSION: SUPERUSER
  DatabaseConnection getDefaultProductConnection()
                                                 throws (1: shared.RequestFailed requestError),

  // PERMISSION: SUPERUSER
  bool addProduct(1: ProductConfiguration product)
                  throws (1: shared.RequestFailed requestError),

  // PERMISSION: PRODUCT_ADMIN (for basic metadata editing),
  //             SUPERUSER     (for connection configuration editing)
  bool editProduct(1: i64 productId,
                   2: ProductConfiguration newConfiguration)
                   throws (1: shared.RequestFailed requestError),

  // PERMISSION: SUPERUSER
  bool removeProduct(1: i64 productId)
                     throws (1: shared.RequestFailed requestError),

  // *** Handling product creation / removal requests *** //

  // Submit a request for creating a new product or removing an existing one.
  // Any logged-in user may submit; for PRODUCT_REMOVAL the caller must be
  // PRODUCT_ADMIN of the target product.
  i64 requestProduct(1: string contactEmail,
                     2: string endpoint,
                     3: ProductRequestType requestType)
                     throws (1: shared.RequestFailed requestError),

  // List all product requests.
  // PERMISSION: SUPERUSER
  ProductRequests getProductRequests()
                                     throws (1: shared.RequestFailed requestError),

  // Approve a pending product request and immediately create or remove the product.
  // PERMISSION: SUPERUSER
  bool approveProductRequest(1: i64 requestId)
                             throws (1: shared.RequestFailed requestError),

  // Reject a pending product request.
  // PERMISSION: SUPERUSER
  bool rejectProductRequest(1: i64 requestId)
                            throws (1: shared.RequestFailed requestError)

}
