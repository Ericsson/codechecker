<template>
  <v-container fluid>
    <v-data-table-server
      v-model:page="page"
      v-model:items-per-page="itemsPerPage"
      v-model:sort-by="sortBy"
      class="products-table clickable-rows"
      :headers="headers"
      :items="products"
      :loading="loading"
      :items-per-page-options="itemsPerPageOptions"
      :items-length="itemsLength"
      loading-text="Loading products..."
      item-key="endpoint"
      @update:options="fetchProducts"
      @click:row="onRowClick"
    >
      <template v-slot:top>
        <v-toolbar
          flat
          class="mb-4"
          color="transparent"
        >
          <v-row>
            <v-col align-self="center">
              <v-text-field
                v-model="productNameSearch"
                class="ml-4"
                label="Search for products..."
                hide-details
                clearable
                density="compact"
                color="primary"
                variant="outlined"
                prepend-inner-icon="mdi-magnify"
              />
            </v-col>

            <v-spacer />

            <v-col cols="auto" align="right">
              <span>
                <edit-announcement-btn
                  v-if="isSuperUser"
                />

                <edit-global-permission-btn
                  v-if="isSuperUser"
                />

                <new-product-btn
                  v-if="isSuperUser"
                  :is-super-user="isSuperUser"
                  @on-complete="onCompleteNewProduct"
                />

                <v-btn
                  v-if="isSuperUser"
                  id="product-requests-btn"
                  class="mr-2"
                  height="40"
                  color="primary"
                  variant="outlined"
                  :to="{ name: 'product-requests' }"
                >
                  <template v-slot:prepend>
                    <v-icon>mdi-inbox-full</v-icon>
                  </template>
                  Product requests
                </v-btn>

                <request-product-btn />
              </span>

              <v-btn
                icon="mdi-refresh"
                title="Reload products"
                color="primary"
                class="mr-2"
                @click="fetchProducts"
              />
            </v-col>
          </v-row>
        </v-toolbar>
      </template>

      <template #item.displayedName="{ item }">
        <product-name-column :product="item" />
      </template>

      <template #item.admins="{ item }">
        <span
          v-for="admin in item.admins"
          :key="admin"
          class="v-chip-max-width-wrapper"
        >
          <v-chip
            color="primary"
            class="mr-2 my-1"
            variant="tonal"
            :title="admin"
          >
            <template v-slot:prepend>
              <v-icon
                class="mr-2"
              >
                mdi-account-circle
              </v-icon>
            </template>
            {{ admin }}
          </v-chip>
        </span>
      </template>

      <template #item.runCount="{ item }">
        <v-chip
          :style="{
            color: gradientColor.getGradientTextColor(item.runCount, 500) 
          }"
          :color="gradientColor.getTonalGradientColor(item.runCount, 500)"
          size="small"
          variant="flat"
        >
          {{ item.runCount }}
        </v-chip>
      </template>

      <template #item.latestStoreToProduct="{ item }">
        <v-chip
          v-if="item.latestStoreToProduct"
          class="ma-2"
          color="primary"
          variant="tonal"
        >
          <template v-slot:prepend>
            <v-icon
              class="mr-2"
            >
              mdi-calendar-range
            </v-icon>
          </template>
          {{ prettifyDate(item.latestStoreToProduct) }}
        </v-chip>
      </template>

      <template v-slot:item.actions="{ item }">
        <div class="text-no-wrap" @click.stop>
          <edit-product-btn
            v-if="item.administrating"
            :product="item"
            :is-super-user="isSuperUser"
            @on-complete="onCompleteEditProduct"
          />
          <delete-product-btn
            v-if="isSuperUser"
            :product="item"
            @on-complete="deleteProduct"
          />
        </div>
      </template>
    </v-data-table-server>
  </v-container>
</template>

<script setup>
import { onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { useDateUtils } from "@/composables/useDateUtils";
import { useGradientColor } from "@/composables/useGradientColor";

import _ from "lodash";

const route = useRoute();
const router = useRouter();
const gradientColor = useGradientColor();
const { prettifyDate } = useDateUtils();


import { authService, handleThriftError, prodService } from "@cc-api";
import { DBStatus, Permission } from "@cc/shared-types";
import { ProductSortMode } from "@cc/prod-types";

import { EditGlobalPermissionBtn } from "@/components/Product/Permission";
import {
  DeleteProductBtn,
  EditAnnouncementBtn,
  EditProductBtn,
  NewProductBtn,
  ProductNameColumn,
  RequestProductBtn
} from "@/components/Product/";

const itemsPerPageOptions = [
  { value: 25, title: "25" },
  { value: 50, title: "50" },
  { value: 100, title: "100" }
];

const sortBy = ref([]);
const page = ref(parseInt(route.query["page"]) || 1);
const itemsPerPage = ref(
  parseInt(route.query["items-per-page"]) || itemsPerPageOptions[0].value
);
const productNameSearch = ref(null);
const loading = ref(null);
const products = ref([]);
const isSuperUser = ref(false);
const isAdminOfAnyProduct = ref(false);
const itemsLength = ref(0);

function updateUrl() {
  const defaultItemsPerPage = itemsPerPageOptions[0].value;
  const sort = sortBy.value?.[0];

  router.replace({
    query: {
      ...route.query,
      "page": page.value === 1 ? undefined : page.value,
      "items-per-page": itemsPerPage.value === defaultItemsPerPage
        ? undefined : itemsPerPage.value,
      "sort-by": sort?.key,
      "sort-desc": sort ? sort.order === "desc" : undefined,
    }
  }).catch(() => {});
}

watch([ page, itemsPerPage, sortBy ], updateUrl, { deep: true });

const debouncedSearchHandler = _.debounce(() => {
  router.replace({
    query: {
      ...route.query,
      "name": productNameSearch.value || undefined
    }
  }).catch(() => {});

  // A new filter can shrink the result set below the current offset.
  page.value = 1;

  refreshProducts();
}, 500);

watch(productNameSearch, debouncedSearchHandler);

const headers = ref([
  {
    title: "Name",
    key: "displayedName",
    sortable: true
  },
  {
    title: "Admins",
    key: "admins",
    sortable: false
  },
  {
    title: "Number of runs",
    key: "runCount",
    align: "center",
    sortable: true
  },
  {
    title: "Latest store to product",
    key: "latestStoreToProduct",
    align: "center",
    sortable: true
  },
  {
    title: "Actions",
    key: "actions",
    align: "center",
    sortable: false
  },
]);

onMounted(() => {
  if (route.query["sort-by"]) {
    sortBy.value = [ {
      key: route.query["sort-by"],
      order: route.query["sort-desc"] === "true" ? "desc" : "asc"
    } ];
  }

  getTotalProducts();
  initializeComponent();
});

function nameFilter() {
  return productNameSearch.value ? `*${productNameSearch.value}*` : null;
}

function getTotalProducts() {
  prodService.getClient().getProductCount(
    null,
    nameFilter(),
    handleThriftError(count => {
      itemsLength.value = count.toNumber();
    })
  );
}

function refreshProducts() {
  getTotalProducts();
  fetchProducts();
}

function onRowClick(event, { item }) {
  if (!item.accessible || item.databaseStatus !== DBStatus.OK) return;

  router.push({ name: "runs", params: { endpoint: item.endpoint } });
}

function fetchProducts() {
  loading.value = true;

  prodService.getClient().getProducts(
    null,
    nameFilter(),
    itemsPerPage.value,
    itemsPerPage.value * (page.value - 1),
    getSortingMode(),
    handleThriftError(_products => {
      products.value = _products.map(product => {
        const description = product.description_b64 ?
          window.atob(product.description_b64) : null;
        const displayedName = product.displayedName_b64 ?
          window.atob(product.displayedName_b64) : null;

        return {
          description,
          displayedName,
          ...product
        };
      });

      loading.value = false;
    }));
}

function getSortingMode() {
  const sort = sortBy.value?.[0];
  const desc = sort?.order === "desc";

  switch (sort?.key) {
  case "displayedName":
    return desc ? ProductSortMode.NAMES_DESC : ProductSortMode.NAMES_ASC;
  case "runCount":
    return desc ? ProductSortMode.RUNS_DESC : ProductSortMode.RUNS_ASC;
  case "latestStoreToProduct":
    return desc
      ? ProductSortMode.LATEST_STORE_DESC
      : ProductSortMode.LATEST_STORE_ASC;
  default:
    // No column selected -> accessible-to-current-user products first.
    return ProductSortMode.ACCESSRIGHT;
  }
}

function onCompleteNewProduct() {
  refreshProducts();
}

function onCompleteEditProduct() {
  refreshProducts();
}

function deleteProduct() {
  refreshProducts();
}

function initializeComponent() {
  productNameSearch.value = route.query["name"] || null;

  authService.getClient().hasPermission(Permission.SUPERUSER, "",
    handleThriftError(superUser => {
      isSuperUser.value = superUser;

      if (!superUser) {
        prodService.getClient().isAdministratorOfAnyProduct(
          handleThriftError(isAdmin => {
            isAdminOfAnyProduct.value = isAdmin;

            if (!isAdmin) {
              headers.value.splice(
                headers.value.findIndex(h => h.key === "actions"), 1
              );
            }
          }));
      }
    }));

  if (!productNameSearch.value) {
    fetchProducts();
  }
}
</script>

<style lang="scss" scoped>
.v-list-item__subtitle {
  white-space: normal;
}

.v-chip-max-width-wrapper {
  display: inline-block;
  max-width: 150px;

  :deep(.v-chip__content) {
    line-height: 32px;
    display: inline-block !important;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    position: relative;
  }
}

:deep(tbody tr) {
  .v-list-item-title a {
    text-decoration: none;
  }

  &:hover .v-list-item-title a {
    text-decoration: underline;
  }
}

// For center-aligned sortable columns, Vuetify centers the whole header
// content group (title + sort icon), which shifts the title left of the
// column's true center. Add an invisible spacer of the same width as the
// sort icon on the left so the title is balanced and centered over the
// column. Only sortable headers get the spacer, since non-sortable ones have
// no sort icon to balance against.
.products-table
  :deep(
    th.v-data-table-column--align-center.v-data-table__th--sortable
    .v-data-table-header__content
  ) {
  &::before {
    content: "";
    display: inline-block;
    width: 18px;
    flex: 0 0 auto;
  }
}

.clickable-rows :deep(tbody tr) {
  cursor: pointer;
}
</style>