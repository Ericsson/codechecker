<template>
  <v-container fluid>
    <v-card flat>
      <v-toolbar flat color="transparent" class="mb-2">
        <v-btn
          icon="mdi-arrow-left"
          variant="text"
          title="Back to products"
          :to="{ name: 'products' }"
        />
        <v-toolbar-title>Product Requests</v-toolbar-title>
        <v-spacer />
        <v-btn
          icon="mdi-refresh"
          title="Reload requests"
          color="primary"
          @click="fetchRequests"
        />
      </v-toolbar>

      <v-alert
        v-if="!loading && !isSuperUser"
        type="warning"
        variant="tonal"
        class="ma-4"
      >
        Only superusers can view and manage product requests.
      </v-alert>

      <v-data-table
        v-else
        :headers="headers"
        :items="requests"
        :loading="loading"
        loading-text="Loading product requests..."
        item-key="id"
      >
        <template #item.requestType="{ item }">
          <v-chip
            size="small"
            variant="tonal"
            :color="
              item.requestType === ProductRequestType.NEW_PRODUCT
                ? 'primary'
                : 'warning'
            "
          >
            {{
              item.requestType === ProductRequestType.NEW_PRODUCT
                ? "New product"
                : "Remove product"
            }}
          </v-chip>
        </template>

        <template #item.status="{ item }">
          <v-chip
            size="small"
            variant="flat"
            :color="statusColor(item.status)"
          >
            {{ statusLabel(item.status) }}
          </v-chip>
        </template>

        <template #item.requestDate="{ item }">
          {{ prettifyDate(item.requestDate) }}
        </template>

        <template #item.actions="{ item }">
          <div
            v-if="item.status === ProductRequestStatus.NEW"
            class="text-no-wrap"
          >
            <v-btn
              size="small"
              color="success"
              variant="flat"
              class="mr-2"
              :loading="busyId === item.id"
              @click="approve(item)"
            >
              Approve
            </v-btn>
            <v-btn
              size="small"
              color="error"
              variant="outlined"
              :loading="busyId === item.id"
              @click="reject(item)"
            >
              Reject
            </v-btn>
          </div>
        </template>
      </v-data-table>
    </v-card>
  </v-container>
</template>

<script setup>
import { onMounted, ref } from "vue";
import { useStore } from "vuex";

import { authService, handleThriftError, prodService } from "@cc-api";
import { ProductRequestStatus, ProductRequestType } from "@cc/prod-types";
import { Permission } from "@cc/shared-types";

import { useDateUtils } from "@/composables/useDateUtils";
import { ADD_ERROR } from "@/store/mutations.type";

const store = useStore();
const { prettifyDate } = useDateUtils();

const loading = ref(true);
const isSuperUser = ref(false);
const requests = ref([]);
const busyId = ref(null);

const headers = [
  { title: "ID", key: "id" },
  { title: "User", key: "userName" },
  { title: "Contact Email", key: "contactEmail" },
  { title: "Endpoint", key: "endpoint" },
  { title: "Type", key: "requestType" },
  { title: "Status", key: "status" },
  { title: "Approver", key: "approver" },
  { title: "Requested At", key: "requestDate" },
  { title: "Actions", key: "actions", sortable: false }
];

function statusLabel(status) {
  if (status === ProductRequestStatus.APPROVED) return "Approved";
  if (status === ProductRequestStatus.REJECTED) return "Rejected";
  return "New";
}

function statusColor(status) {
  if (status === ProductRequestStatus.APPROVED) return "success";
  if (status === ProductRequestStatus.REJECTED) return "error";
  return "info";
}

function fetchRequests() {
  if (!isSuperUser.value) {
    loading.value = false;
    return;
  }

  loading.value = true;
  prodService.getClient().getProductRequests(
    handleThriftError(items => {
      requests.value = items;
      loading.value = false;
    }, err => {
      loading.value = false;
      store.commit(ADD_ERROR, {
        title: "Failed to load product requests",
        message: err instanceof Error ? err.message : "Failed to load requests."
      });
    })
  );
}

function approve(item) {
  busyId.value = item.id;
  prodService.getClient().approveProductRequest(
    item.id,
    handleThriftError(() => {
      busyId.value = null;
      fetchRequests();
    }, err => {
      busyId.value = null;
      store.commit(ADD_ERROR, {
        title: "Failed to approve product request",
        message: err instanceof Error ? err.message : "Approval failed."
      });
    })
  );
}

function reject(item) {
  busyId.value = item.id;
  prodService.getClient().rejectProductRequest(
    item.id,
    handleThriftError(() => {
      busyId.value = null;
      fetchRequests();
    }, err => {
      busyId.value = null;
      store.commit(ADD_ERROR, {
        title: "Failed to reject product request",
        message: err instanceof Error ? err.message : "Rejection failed."
      });
    })
  );
}

onMounted(() => {
  authService.getClient().hasPermission(
    Permission.SUPERUSER,
    "",
    handleThriftError(superUser => {
      isSuperUser.value = superUser;
      fetchRequests();
    }, () => {
      loading.value = false;
    })
  );
});
</script>
