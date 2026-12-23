<template>
  <ConfirmDialog
    v-model="dialog"
    max-width="50%"
    title="Request product change"
    icon="mdi-playlist-plus"
    @confirm="submit"
  >
    <template v-slot:activator="{ props: activatorProps }">
      <v-btn
        id="request-product-btn"
        class="mr-2"
        v-bind="activatorProps"
        height="40"
        color="primary"
        variant="outlined"
      >
        <template v-slot:prepend>
          <v-icon>mdi-playlist-plus</v-icon>
        </template>
        Request product
      </v-btn>
    </template>

    <template v-slot:content>
      <v-form ref="form" v-model="isValid">
        <v-radio-group
          v-model="requestType"
          inline
          label="Request type"
          class="mb-2"
        >
          <v-radio
            label="New product"
            :value="ProductRequestType.NEW_PRODUCT"
          />
          <v-radio
            label="Remove product"
            :value="ProductRequestType.PRODUCT_REMOVAL"
          />
        </v-radio-group>

        <v-alert
          v-if="requestType === ProductRequestType.NEW_PRODUCT"
          type="info"
          variant="tonal"
          density="compact"
          class="mb-4"
        >
          When your new product request is approved, you will be assigned as
          the product's admin.
        </v-alert>
        <v-alert
          v-else
          type="info"
          variant="tonal"
          density="compact"
          class="mb-4"
        >
          Only an admin of the target product can submit a removal request.
        </v-alert>

        <v-text-field
          v-model="contactEmail"
          label="Contact email *"
          variant="outlined"
          density="compact"
          :rules="emailRules"
          class="mb-2"
        />

        <v-text-field
          v-model="endpoint"
          label="Product endpoint *"
          variant="outlined"
          density="compact"
          :rules="endpointRules"
        />
      </v-form>
    </template>
  </ConfirmDialog>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { useStore } from "vuex";

import { handleThriftError, prodService } from "@cc-api";
import { ProductRequestType } from "@cc/prod-types";

import { ADD_ERROR } from "@/store/mutations.type";
import ConfirmDialog from "@/components/ConfirmDialog";

const emit = defineEmits([ "on-complete" ]);
const store = useStore();

const dialog = ref(false);
const isValid = ref(false);
const form = ref(null);
const requestType = ref(ProductRequestType.NEW_PRODUCT);
const contactEmail = ref("");
const endpoint = ref("");

const emailRules = [
  v => !!(v && v.trim()) || "Contact email is required",
  v => (v && v.includes("@")) || "Enter a valid contact email"
];

const endpointRules = computed(() => [
  v => !!(v && v.trim()) || "Product endpoint is required",
  v =>
    requestType.value !== ProductRequestType.NEW_PRODUCT ||
    /^[A-Za-z0-9_-]+$/.test((v || "").trim()) ||
    "Endpoint may only contain letters, numbers, '-' and '_'"
]);

function resetForm() {
  requestType.value = ProductRequestType.NEW_PRODUCT;
  contactEmail.value = "";
  endpoint.value = "";
  form.value?.resetValidation?.();
}

watch(dialog, isOpen => {
  if (!isOpen) {
    resetForm();
  }
});

async function submit() {
  const result = await form.value.validate();
  if (!result.valid) return;

  prodService.getClient().requestProduct(
    contactEmail.value.trim(),
    endpoint.value.trim(),
    requestType.value,
    handleThriftError(() => {
      emit("on-complete");
      dialog.value = false;
      resetForm();
    }, err => {
      store.commit(ADD_ERROR, {
        title: "Could not submit product request",
        message: err instanceof Error
          ? err.message
          : "Failed to submit the product request."
      });
    })
  );
}
</script>
