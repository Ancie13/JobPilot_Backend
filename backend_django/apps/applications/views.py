from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.applications.models import ApplicationNote, ApplicationStatusHistory, JobApplication
from apps.applications.pagination import ApplicationPagination
from apps.applications.serializers import (
    ApplicationCreateSerializer,
    ApplicationFiltersSerializer,
    ApplicationNoteCreateSerializer,
    ApplicationNoteSerializer,
    ApplicationUpdateSerializer,
    ApplicationStatusHistorySerializer,
    JobApplicationDetailSerializer,
    JobApplicationListSerializer,
    StatusChangeSerializer,
    find_duplicate,
)
from apps.applications.services import change_application_status


class ApplicationListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    pagination_class = ApplicationPagination

    def get(self, request):
        filters = ApplicationFiltersSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        values = filters.validated_data
        queryset = JobApplication.objects.filter(user=request.user).select_related("resume")
        if values.get("status"):
            queryset = queryset.filter(status=values["status"])
        if values.get("company"):
            queryset = queryset.filter(company__icontains=values["company"].strip())
        if values.get("position"):
            queryset = queryset.filter(title__icontains=values["position"].strip())
        if values.get("source"):
            queryset = queryset.filter(application_source__icontains=values["source"].strip())
        if values.get("provider"):
            queryset = queryset.filter(source__iexact=values["provider"].strip())
        if values.get("date_from"):
            queryset = queryset.filter(application_date__gte=values["date_from"])
        if values.get("date_to"):
            queryset = queryset.filter(application_date__lte=values["date_to"])

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, request, view=self)
        data = JobApplicationListSerializer(page, many=True).data
        return paginator.get_paginated_response(data)

    def post(self, request):
        serializer = ApplicationCreateSerializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        duplicate = find_duplicate(request.user, serializer.validated_data)
        if duplicate:
            return Response(
                {
                    "detail": "This job is already saved in your applications.",
                    "application_id": duplicate.pk,
                },
                status=status.HTTP_409_CONFLICT,
            )

        data = dict(serializer.validated_data)
        status_note = data.pop("status_note", "")
        try:
            with transaction.atomic():
                application = JobApplication.objects.create(user=request.user, **data)
                ApplicationStatusHistory.objects.create(
                    application=application,
                    previous_status="",
                    new_status=application.status,
                    note=status_note,
                )
        except IntegrityError:
            duplicate = find_duplicate(request.user, serializer.validated_data)
            if duplicate:
                return Response(
                    {
                        "detail": "This job is already saved in your applications.",
                        "application_id": duplicate.pk,
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            raise
        return Response(
            JobApplicationDetailSerializer(application).data,
            status=status.HTTP_201_CREATED,
        )


class ApplicationDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get_object(self, request, pk):
        return get_object_or_404(
            JobApplication.objects.select_related("resume"), pk=pk, user=request.user
        )

    def get(self, request, pk):
        return Response(JobApplicationDetailSerializer(self.get_object(request, pk)).data)

    def patch(self, request, pk):
        application = self.get_object(request, pk)
        serializer = ApplicationUpdateSerializer(
            application,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(JobApplicationDetailSerializer(application).data)

    def delete(self, request, pk):
        application = self.get_object(request, pk)
        application.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class ApplicationStatusView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        application = get_object_or_404(JobApplication, pk=pk, user=request.user)
        serializer = StatusChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        application = change_application_status(
            application=application,
            new_status=serializer.validated_data["status"],
            note=serializer.validated_data.get("note", ""),
        )
        return Response(JobApplicationDetailSerializer(application).data)


class ApplicationHistoryView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        application = get_object_or_404(JobApplication, pk=pk, user=request.user)
        history = ApplicationStatusHistory.objects.filter(application=application)
        return Response(ApplicationStatusHistorySerializer(history, many=True).data)


class ApplicationNotesView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        application = get_object_or_404(JobApplication, pk=pk, user=request.user)
        serializer = ApplicationNoteCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = ApplicationNote.objects.create(
            application=application, **serializer.validated_data
        )
        return Response(
            ApplicationNoteSerializer(note).data,
            status=status.HTTP_201_CREATED,
        )
